"""助手 LangChain Tools：modules 侧工厂，用 @tool 包业务能力。

ai 层只收 BaseTool 列表做 bind_tools / create_react_agent，禁止反向 import modules。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.infra.cache import cache_get, cache_set
from app.modules.fridge.schemas import FridgeItemIn
from app.modules.fridge.service import FridgeService
from app.modules.kitchen.service import KitchenService
from app.modules.knowledge.schemas import AskIn
from app.modules.knowledge.service import KnowledgeService
from app.modules.meal_plan.service import MealPlanService
from app.modules.meals.schemas import MealCreate, MealItem
from app.modules.meals.service import MealService
from app.modules.nutrition.service import NutritionService, build_advice, build_weekly_report
from app.modules.profile.service import ProfileService
from app.modules.recognize.schemas import ManualFoodItem
from app.modules.recognize.service import RecognizeService
from app.modules.shiyun.service import ShiyunService


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _with_seq(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """给助手展示用的从 1 开始的序号；id 仍留给改删工具。"""
    return [{**row, "seq": index} for index, row in enumerate(rows, 1)]


def _foods(raw: list[dict[str, Any]] | str) -> list[ManualFoodItem]:
    rows = json.loads(raw) if isinstance(raw, str) else raw
    return [ManualFoodItem.model_validate(item) for item in rows]


def preview_log_meal(
    session: Session,
    user_id: int,
    foods: list[dict[str, Any]] | str,
    meal_type: str = "lunch",
) -> dict[str, Any]:
    """服务端换算记餐营养，供确认卡展示，不入库。"""
    parsed = _foods(foods)
    result = RecognizeService.analyze_manual_meal(parsed, meal_type=meal_type)
    profile = ProfileService(session).get_profile(user_id)
    hits = [
        token
        for token in [*(profile.get("allergens") or []), *(profile.get("avoid_foods") or [])]
        if token and any(token in (food.name or "") for food in result.foods)
    ]
    return {
        "foods": [
            {
                "name": food.name,
                "weight_g": food.weight_g,
                "calories": getattr(food.nutrition, "calories", 0) or 0,
            }
            for food in result.foods
        ],
        "calories": getattr(result.summary, "calories", 0) or 0,
        "warnings": hits,
        "unmatched": list(result.unmatched_names or []),
    }


def plan_draft_key(user_id: int) -> str:
    return f"asst_plan_draft:{user_id}"


def remember_plan_draft(user_id: int, draft: dict[str, Any]) -> None:
    if isinstance(draft, dict) and draft.get("days"):
        cache_set(plan_draft_key(user_id), draft, ttl_sec=3600)


def last_plan_draft(user_id: int) -> dict[str, Any] | None:
    data = cache_get(plan_draft_key(user_id))
    return data if isinstance(data, dict) and data.get("days") else None


def build_assistant_tools(session: Session, user_id: int) -> list[BaseTool]:
    """当前已接线工具；查询直接执行，写入由 HITL 拦住。"""

    @tool
    def fridge_alerts() -> str:
        """查询用户冰箱临期与过期预警，返回 JSON（alerts/count/counts）。"""
        data = FridgeService(session).alerts(user_id=user_id)
        data["alerts"] = _with_seq(data.get("alerts") or [])
        return _json(data)

    @tool
    def fridge_list() -> str:
        """查询用户冰箱全部库存与临期状态。展示用 seq，改删用 id。"""
        data = FridgeService(session).list_with_expiry(user_id=user_id)
        data["items"] = _with_seq(data.get("items") or [])
        return _json(data)

    @tool
    def add_fridge_item(
        name: str,
        quantity: str = "1 份",
        location: str = "冷藏",
        expiry_date: str | None = None,
        category: str = "其他",
    ) -> str:
        """向冰箱添加食材。写入前需用户确认。用户没说保质期时不要传 expiry_date。"""
        payload = FridgeItemIn(
            name=name,
            quantity=quantity,
            location=location,  # type: ignore[arg-type]
            expiry_date=date.fromisoformat(expiry_date) if expiry_date else None,
            category=category,
        )
        return _json(FridgeService(session).add(payload, user_id=user_id))

    @tool
    def update_fridge_item(
        item_id: int,
        name: str | None = None,
        quantity: str | None = None,
        location: str | None = None,
        expiry_date: str | None = None,
        category: str | None = None,
    ) -> str:
        """按 fridge_list 返回的 id 更新一件冰箱物品。禁止把 seq 或件数当成 item_id。写入前需用户确认。"""
        items = FridgeService(session).list_with_expiry(user_id=user_id)["items"]
        current = next((row for row in items if int(row["id"]) == int(item_id)), None)
        if current is None:
            return _json({"success": False, "message": "食材不存在"})
        payload = FridgeItemIn(
            name=name or current["name"],
            quantity=quantity or current["quantity"],
            location=location or current["location"],
            expiry_date=(
                date.fromisoformat(expiry_date)
                if expiry_date
                else (date.fromisoformat(current["expiry_date"]) if current.get("expiry_date") else None)
            ),
            category=category or current["category"],
            item_type=current.get("item_type") or "ingredient",
            alias=current.get("alias"),
            note=current.get("note"),
        )
        ok = FridgeService(session).update(item_id, payload, user_id=user_id)
        return _json({"success": ok, "item_id": item_id})

    @tool
    def delete_fridge_item(item_id: int) -> str:
        """按 fridge_list 返回的 id 移除一件冰箱食材。禁止把 seq 或件数当成 item_id。写入前需用户确认。"""
        return _json({"success": FridgeService(session).delete(item_id, user_id=user_id)})

    @tool
    def ask_guide(question: str) -> str:
        """基于膳食指南 RAG 回答营养/食品安全问题。question 为用户原话或改写后的问题。"""
        return _json(KnowledgeService().ask(AskIn(question=question, top_k=4)))

    @tool
    def get_profile() -> str:
        """读取当前用户健康档案与每日营养目标。"""
        return _json(ProfileService(session).get_profile(user_id))

    @tool
    def patch_profile(
        nickname: str | None = None,
        gender: str | None = None,
        age: int | None = None,
        height_cm: float | None = None,
        weight_kg: float | None = None,
        activity_level: str | None = None,
        goal: str | None = None,
        allergens: list[str] | None = None,
        avoid_foods: list[str] | None = None,
        preferences: list[str] | None = None,
        allergens_add: list[str] | None = None,
        allergens_remove: list[str] | None = None,
        avoid_foods_add: list[str] | None = None,
        avoid_foods_remove: list[str] | None = None,
        preferences_add: list[str] | None = None,
        preferences_remove: list[str] | None = None,
    ) -> str:
        """修改健康档案任意字段。先合并当前档案再保存，写入前需用户确认。"""
        return _json(
            ProfileService(session).patch_profile(
                user_id,
                {
                    "nickname": nickname,
                    "gender": gender,
                    "age": age,
                    "height_cm": height_cm,
                    "weight_kg": weight_kg,
                    "activity_level": activity_level,
                    "goal": goal,
                    "allergens": allergens,
                    "avoid_foods": avoid_foods,
                    "preferences": preferences,
                    "allergens_add": allergens_add,
                    "allergens_remove": allergens_remove,
                    "avoid_foods_add": avoid_foods_add,
                    "avoid_foods_remove": avoid_foods_remove,
                    "preferences_add": preferences_add,
                    "preferences_remove": preferences_remove,
                },
            )
        )

    @tool
    def meals_today() -> str:
        """查询今日三餐记录。"""
        return _json({"meals": MealService(session).today(user_id=user_id)})

    @tool
    def meals_history(days: int = 7) -> str:
        """查询近几天饮食记录。"""
        return _json({"meals": MealService(session).history(days=days, user_id=user_id)})

    @tool
    def analyze_manual_meal(foods: list[dict[str, Any]], meal_type: str = "lunch") -> str:
        """按菜名和克重换算营养，不入库。foods 每项需含 name、weight_g。"""
        result = RecognizeService.analyze_manual_meal(_foods(foods), meal_type=meal_type)
        return _json(result.model_dump())

    @tool
    def log_meal(foods: list[dict[str, Any]], meal_type: str = "lunch") -> str:
        """记录一餐。缺克重时不要调用。热量由服务端换算，写入前需用户确认。"""
        parsed = _foods(foods)
        if any(item.weight_g <= 0 for item in parsed):
            return _json({"need_weight": True, "message": "请补充每道菜的克重后再记餐"})
        result = RecognizeService.analyze_manual_meal(parsed, meal_type=meal_type)
        items = []
        for food in result.foods:
            nutri = food.nutrition
            items.append(
                MealItem(
                    name=food.name,
                    category=food.category,
                    weight_g=food.weight_g,
                    calories=getattr(nutri, "calories", 0) or 0,
                    protein_g=getattr(nutri, "protein_g", 0) or 0,
                    fat_g=getattr(nutri, "fat_g", 0) or 0,
                    carbs_g=getattr(nutri, "carbs_g", 0) or 0,
                    fiber_g=getattr(nutri, "fiber_g", 0) or 0,
                )
            )
        meal_id = MealService(session).create(
            MealCreate(meal_type=meal_type, source="assistant", items=items),
            user_id=user_id,
        )
        profile = ProfileService(session).get_profile(user_id)
        hits = [
            token
            for token in [*(profile.get("allergens") or []), *(profile.get("avoid_foods") or [])]
            if token and any(token in (food.name or "") for food in result.foods)
        ]
        return _json({"meal_id": meal_id, "summary": result.summary.model_dump(), "warnings": hits})

    @tool
    def clone_meal(meal_id: int, meal_type: str | None = None) -> str:
        """按 meals_today / meals_history 返回的 meal_id 复刻一餐。写入前需用户确认。"""
        new_id = MealService(session).clone_meal(meal_id, user_id=user_id, target_meal_type=meal_type)
        return _json({"meal_id": new_id})

    @tool
    def delete_meal(meal_id: int) -> str:
        """按 meals_today / meals_history 返回的 meal_id 删除一餐。写入前需用户确认。"""
        return _json({"success": MealService(session).delete(meal_id, user_id=user_id)})

    @tool
    def nutrition_summary() -> str:
        """查询今日营养汇总与目标达成。"""
        return _json(NutritionService(session).today_summary(user_id=user_id))

    @tool
    def nutrition_trend(days: int = 7) -> str:
        """查询近几天营养趋势。"""
        return _json(NutritionService(session).trend(user_id=user_id, days=days))

    @tool
    def nutrition_advice() -> str:
        """根据今日摄入给出膳食改进建议。"""
        summary = NutritionService(session).today_summary(user_id=user_id)
        return _json(build_advice(summary))

    @tool
    def save_weekly_report() -> str:
        """生成并保存近 7 天营养周报。写入前需用户确认。"""
        trend_data = NutritionService(session).trend(user_id=user_id, days=7)
        report = build_weekly_report(trend_data)
        end_d = date.today()
        start_d = end_d - timedelta(days=6)
        NutritionService(session).save_weekly_report(user_id, start_d, end_d, report)
        return _json(report)

    @tool
    def latest_meal_plan() -> str:
        """读取最近一次已保存的膳食方案。"""
        return _json({"plan": MealPlanService(session).get_latest(user_id)})

    @tool
    async def preview_meal_plan(plan_type: str = "week", use_fridge: bool = True) -> str:
        """预览一日或一周膳食方案，不落库。"""
        data = await MealPlanService(session).preview_generate(
            user_id=user_id, plan_type=plan_type, use_fridge=use_fridge
        )
        remember_plan_draft(user_id, data)
        return _json(data)

    @tool
    def save_meal_plan(draft: dict[str, Any]) -> str:
        """保存 preview_meal_plan 返回的完整草稿，必须原样包含 days。写入前需用户确认。"""
        return _json(MealPlanService(session).save_plan(user_id, draft))

    @tool
    def preview_replace_plan_item(item_id: int, reason: str = "换个口味") -> str:
        """预览替换方案中的某一餐，不落库。"""
        return _json(MealPlanService(session).preview_replace(user_id, item_id, reason))

    @tool
    def apply_replace_plan_item(item_id: int, draft: dict[str, Any]) -> str:
        """按 latest_meal_plan 返回的餐次 id 覆盖某一餐。写入前需用户确认。"""
        return _json(MealPlanService(session).apply_replace(user_id, item_id, draft))

    @tool
    def suggest_recipes(meal_type: str = "dinner", people_count: int = 2) -> str:
        """按冰箱和今日缺口生成菜谱建议，不落库。"""
        return _json(KitchenService(session).suggest_recipes(meal_type, people_count, user_id))

    @tool
    def replace_dish(dish_name: str, meal_type: str = "dinner", reason: str = "换个口味") -> str:
        """替换一道菜的建议，不落库。"""
        profile = ProfileService(session).get_profile(user_id)
        avoid = [*(profile.get("allergens") or []), *(profile.get("avoid_foods") or [])]
        return _json(
            KitchenService(session).replace_dish(dish_name, meal_type, avoid=avoid, reason=reason)
        )

    @tool
    def cooking_steps(dish_name: str, ingredients: str = "") -> str:
        """生成一道菜的分步烹饪流程，不落库。"""
        return _json(KitchenService(session).cooking_steps(dish_name, ingredients))

    @tool
    def clear_stock_recipes() -> str:
        """按临期食材生成清库存菜谱，不落库。"""
        return _json(KitchenService(session).clear_stock_recipes(user_id))

    @tool
    def blind_box() -> str:
        """随机抽一道菜，不落库。"""
        return _json(KitchenService.blind_box())

    @tool
    def shiyun_today(day: str | None = None) -> str:
        """按日期取一条食韵菜谱，缺省为今天。"""
        target = date.fromisoformat(day) if day else date.today()
        return _json(ShiyunService().for_day(target))

    return [
        fridge_alerts,
        fridge_list,
        add_fridge_item,
        update_fridge_item,
        delete_fridge_item,
        ask_guide,
        get_profile,
        patch_profile,
        meals_today,
        meals_history,
        analyze_manual_meal,
        log_meal,
        clone_meal,
        delete_meal,
        nutrition_summary,
        nutrition_trend,
        nutrition_advice,
        save_weekly_report,
        latest_meal_plan,
        preview_meal_plan,
        save_meal_plan,
        preview_replace_plan_item,
        apply_replace_plan_item,
        suggest_recipes,
        replace_dish,
        cooking_steps,
        clear_stock_recipes,
        blind_box,
        shiyun_today,
    ]
