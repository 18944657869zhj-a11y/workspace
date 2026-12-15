"""个性化膳食方案服务：档案目标 + 硬约束（过敏/忌口）+ 按天并行编排 + 校验 + 单餐替换。"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.domain.nutrition import GUIDE
from app.infra.tables import MealPlan as MealPlanRow
from app.infra.tables import MealPlanItem as MealPlanItemRow
from app.llm.chat import get_chat_model
from app.llm.json import invoke_json, parse_json
from app.modules.fridge.service import FridgeService
from app.modules.profile.service import ProfileService

_MEAL_SPLIT = {
    "breakfast": 0.30,
    "lunch": 0.40,
    "dinner": 0.30,
}


def _fallback_day(day_index: int, target: dict[str, Any], avoid_set: set[str]) -> list[dict[str, Any]]:
    """LLM 不可用时的规则兜底食谱，确保主链路可用。"""
    cal = float(target.get("calories", 1800))
    candidates = [
        ("breakfast", "全麦吐司配水煮蛋与无糖豆浆", ["全麦面包", "鸡蛋", "豆浆", "圣女果"], 0.30, "少油高蛋白开启上午"),
        ("lunch", "清蒸鸡胸配杂粮饭与蒜蓉西兰花", ["鸡胸肉", "糙米", "西兰花", "胡萝卜"], 0.40, "主食粗细搭配，蔬菜先吃"),
        ("dinner", "清蒸鲈鱼配豆腐菌菇汤与炒油麦菜", ["鲈鱼", "豆腐", "香菇", "油麦菜"], 0.30, "晚餐清淡少油，控制主食量"),
    ]
    if day_index % 2 == 0:
        candidates[1] = ("lunch", "番茄牛肉烩饭配清炒菠菜", ["牛肉", "番茄", "米饭", "菠菜"], 0.40, "补铁优质蛋白")
        candidates[2] = ("dinner", "虾仁蒸蛋配玉米与凉拌黄瓜", ["虾仁", "鸡蛋", "玉米", "黄瓜"], 0.30, "低脂高蛋白")

    meals: list[dict[str, Any]] = []
    for m_type, dish, ings, ratio, tip in candidates:
        safe_ings = [i for i in ings if not any(av in i for av in avoid_set)]
        m_cal = round(cal * ratio)
        meals.append({
            "day_index": day_index,
            "meal_type": m_type,
            "dish_name": dish,
            "ingredients": safe_ings or ["时令蔬菜", "优质蛋白"],
            "calories": m_cal,
            "protein_g": round(m_cal * 0.2 / 4, 1),
            "fat_g": round(m_cal * 0.25 / 9, 1),
            "carbs_g": round(m_cal * 0.55 / 4, 1),
            "tip": tip,
        })
    return meals


async def _generate_single_day(
    day_index: int,
    target: dict[str, Any],
    hard_constraints: list[str],
    preferences: list[str],
    fridge_names: list[str],
    goal: str,
) -> list[dict[str, Any]]:
    avoid_set = {x.strip() for x in hard_constraints if x.strip()}
    system = (
        "你是专业临床营养师。" + GUIDE
        + "为指定天生成早/中/晚三餐食谱，严格遵守过敏原与忌口硬约束，绝对不能出现禁忌食材。"
        + "只输出 JSON："
        + '{"meals": [{"meal_type": "breakfast|lunch|dinner", "dish_name": "...", '
        + '"ingredients": ["食材1", "食材2"], "calories": 0, "protein_g": 0, "fat_g": 0, "carbs_g": 0, "tip": "一句话提示"}]}'
    )
    user_msg = (
        f"第 {day_index} 天食谱。健康目标：{goal}。"
        f"每日总目标：热量 {target['calories']}kcal，蛋白质 {target['protein_g']}g，脂肪 {target['fat_g']}g，碳水 {target['carbs_g']}g。\n"
        f"【硬约束（严禁出现）】：{'、'.join(hard_constraints) or '无'}\n"
        f"【口味偏好】：{'、'.join(preferences) or '清淡均衡'}\n"
        f"【冰箱现有食材（可优先利用）】：{'、'.join(fridge_names[:10]) or '无'}\n"
        "请确保三餐食材多样，不与常见菜重复。"
    )
    try:
        msg = await get_chat_model().ainvoke([SystemMessage(system), HumanMessage(user_msg)])
        parsed = parse_json(msg.text)
        raw_meals = parsed.get("meals") or []
        valid_meals: list[dict[str, Any]] = []
        for m in raw_meals:
            ings = [str(i).strip() for i in (m.get("ingredients") or []) if str(i).strip()]
            dish = str(m.get("dish_name") or "").strip()
            # 硬约束二次校验：若模型仍误入禁忌食材，丢弃并走兜底
            if any(av in dish or any(av in ing for ing in ings) for av in avoid_set):
                return _fallback_day(day_index, target, avoid_set)
            valid_meals.append({
                "day_index": day_index,
                "meal_type": str(m.get("meal_type") or "lunch"),
                "dish_name": dish or "均衡家常套餐",
                "ingredients": ings,
                "calories": float(m.get("calories") or round(target["calories"] * 0.33)),
                "protein_g": float(m.get("protein_g") or 20),
                "fat_g": float(m.get("fat_g") or 15),
                "carbs_g": float(m.get("carbs_g") or 50),
                "tip": str(m.get("tip") or ""),
            })
        return valid_meals if len(valid_meals) >= 3 else _fallback_day(day_index, target, avoid_set)
    except Exception:  # noqa: BLE001
        return _fallback_day(day_index, target, avoid_set)


def _serialize_plan(plan: MealPlanRow) -> dict[str, Any]:
    days_map: dict[int, list[dict[str, Any]]] = {}
    all_ingredients: set[str] = set()
    for it in sorted(plan.items, key=lambda x: (x.day_index, x.id)):
        if it.is_deleted:
            continue
        ings = json.loads(it.ingredients_json or "[]")
        all_ingredients.update(ings)
        days_map.setdefault(it.day_index, []).append({
            "id": it.id,
            "day_index": it.day_index,
            "meal_type": it.meal_type,
            "dish_name": it.dish_name,
            "ingredients": ings,
            "calories": it.calories,
            "protein_g": it.protein_g,
            "fat_g": it.fat_g,
            "carbs_g": it.carbs_g,
            "tip": it.tip,
        })
    return {
        "plan_id": plan.id,
        "plan_type": plan.plan_type,
        "start_date": plan.start_date.isoformat(),
        "goal": plan.goal,
        "target": json.loads(plan.target_json or "{}"),
        "summary_text": plan.summary_text,
        "variety_count": len(all_ingredients),
        "days": [{"day_index": d, "meals": meals} for d, meals in sorted(days_map.items())],
    }


class MealPlanService:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def generate(self, user_id: int, plan_type: str = "day", use_fridge: bool = True) -> dict[str, Any]:
        prof = ProfileService(self.session).get_profile(user_id)
        target = prof["daily_targets"]
        hard_constraints = [*prof["allergens"], *prof["avoid_foods"]]
        fridge_names = FridgeService(self.session).names(user_id=user_id) if use_fridge else []

        num_days = 7 if plan_type == "week" else 1
        day_results = await asyncio.gather(
            *[
                _generate_single_day(
                    d, target, hard_constraints, prof["preferences"], fridge_names, prof["goal"]
                )
                for d in range(1, num_days + 1)
            ]
        )

        plan = MealPlanRow(
            user_id=user_id,
            plan_type=plan_type,
            start_date=date.today(),
            goal=prof["goal"],
            target_json=json.dumps(target, ensure_ascii=False),
            summary_text=f"基于您的档案目标（{prof['goal']} · 每日 {target['calories']} kcal）生成的{'一周' if plan_type == 'week' else '今日'}膳食方案。",
        )
        self.session.add(plan)
        self.session.flush()

        for meals in day_results:
            for m in meals:
                self.session.add(
                    MealPlanItemRow(
                        plan_id=plan.id,
                        day_index=m["day_index"],
                        meal_type=m["meal_type"],
                        dish_name=m["dish_name"],
                        ingredients_json=json.dumps(m["ingredients"], ensure_ascii=False),
                        calories=m["calories"],
                        protein_g=m["protein_g"],
                        fat_g=m["fat_g"],
                        carbs_g=m["carbs_g"],
                        tip=m["tip"],
                    )
                )
        self.session.flush()
        self.session.refresh(plan)
        return _serialize_plan(plan)

    def get_latest(self, user_id: int) -> dict[str, Any] | None:
        plan = self.session.scalar(
            select(MealPlanRow)
            .where(MealPlanRow.user_id == user_id, MealPlanRow.is_deleted.is_(False))
            .order_by(MealPlanRow.id.desc())
        )
        return _serialize_plan(plan) if plan else None

    def replace_item(self, user_id: int, item_id: int, reason: str = "换个口味") -> dict[str, Any]:
        item = self.session.get(MealPlanItemRow, item_id)
        if item is None or item.is_deleted:
            raise AppException("方案餐次不存在", code=40400, status_code=404)
        plan = self.session.get(MealPlanRow, item.plan_id)
        if plan is None or plan.user_id != user_id:
            raise AppException("无权修改该方案", code=40300, status_code=403)

        prof = ProfileService(self.session).get_profile(user_id)
        hard_constraints = [*prof["allergens"], *prof["avoid_foods"]]
        try:
            rep = invoke_json(
                "你是营养师，按热量预算和忌口替换一道新菜。只输出 JSON："
                '{"dish_name": "...", "ingredients": ["..."], "calories": 0, "protein_g": 0, "fat_g": 0, "carbs_g": 0, "tip": "..."}',
                f"原菜品：{item.dish_name}（{item.meal_type}，目标热量约 {item.calories:.0f} kcal）。"
                f"替换原因：{reason}。严禁包含：{hard_constraints or '无'}。",
            )
            item.dish_name = str(rep.get("dish_name") or f"轻食替代餐（{item.meal_type}）")
            item.ingredients_json = json.dumps(rep.get("ingredients") or ["时令蔬菜", "优质蛋白"], ensure_ascii=False)
            item.calories = float(rep.get("calories") or item.calories)
            item.protein_g = float(rep.get("protein_g") or item.protein_g)
            item.fat_g = float(rep.get("fat_g") or item.fat_g)
            item.carbs_g = float(rep.get("carbs_g") or item.carbs_g)
            item.tip = str(rep.get("tip") or "已按同热量预算替换")
        except Exception:  # noqa: BLE001
            item.dish_name = f"清蒸鱼配时蔬（替代{item.dish_name}）"
            item.ingredients_json = json.dumps(["鲈鱼", "西兰花", "糙米"], ensure_ascii=False)
            item.tip = "已按相近热量为您替换为高蛋白清淡餐"

        self.session.flush()
        return {
            "id": item.id,
            "day_index": item.day_index,
            "meal_type": item.meal_type,
            "dish_name": item.dish_name,
            "ingredients": json.loads(item.ingredients_json),
            "calories": item.calories,
            "protein_g": item.protein_g,
            "fat_g": item.fat_g,
            "carbs_g": item.carbs_g,
            "tip": item.tip,
        }
