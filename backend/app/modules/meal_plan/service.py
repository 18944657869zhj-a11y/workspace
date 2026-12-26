"""个性化膳食方案服务：档案目标 + 硬约束（过敏/忌口）+ 按天并行编排 + 校验 + 单餐替换。

generate 直接落库，preview_generate 只产草稿不写库；save_plan 与 apply_replace 在真正
写库前都会按当前档案再次校验过敏原和忌口，防止模型或旧草稿绕过约束。
单日生成失败时回落到规则兜底食谱 _fallback_day，保证主链路可用。
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.domain.nutrition import GUIDE
from app.infra.tables import MealPlan as MealPlanRow
from app.infra.tables import MealPlanItem as MealPlanItemRow
from app.llm.json import ainvoke_structured, invoke_structured
from app.modules.fridge.service import FridgeService
from app.modules.meal_plan.schemas import PlanDayOut, PlanReplaceOut
from app.modules.profile.service import ProfileService


def _fallback_day(day_index: int, target: dict[str, Any], avoid_set: set[str]) -> list[dict[str, Any]]:
    """LLM 不可用时的规则兜底食谱，确保主链路可用。"""
    cal = float(target.get("calories", 1800))
    # 三餐热量按 30% / 40% / 30% 分配，奇偶日切换菜品避免连续重复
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
        # 逐项剔除命中忌口的食材，全部被剔除时给通用安全食材
        safe_ings = [i for i in ings if not any(av in i for av in avoid_set)]
        m_cal = round(cal * ratio)
        # 宏量营养素按 20% 蛋白 / 25% 脂肪 / 55% 碳水折算克数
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
    """生成某一天的三餐，任何异常或忌口泄漏都回落 _fallback_day。"""
    avoid_set = {x.strip() for x in hard_constraints if x.strip()}
    system = (
        "你是专业临床营养师。" + GUIDE
        + "为指定天生成早/中/晚三餐食谱，严格遵守过敏原与忌口硬约束，绝对不能出现禁忌食材。"
        + "输出结构化 JSON（meals 含 breakfast/lunch/dinner）。"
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
        parsed = await ainvoke_structured(
            PlanDayOut,
            system,
            user_msg,
            feature="meal_plan_day",
            run_name="meal_plan.day",
        )
        valid_meals: list[dict[str, Any]] = []
        for m in parsed.meals:
            ings = [str(i).strip() for i in (m.ingredients or []) if str(i).strip()]
            dish = str(m.dish_name or "").strip()
            # 硬约束二次校验：若模型仍误入禁忌食材，丢弃并走兜底
            if any(av in dish or any(av in ing for ing in ings) for av in avoid_set):
                return _fallback_day(day_index, target, avoid_set)
            valid_meals.append({
                "day_index": day_index,
                "meal_type": str(m.meal_type or "lunch"),
                "dish_name": dish or "均衡家常套餐",
                "ingredients": ings,
                "calories": float(m.calories or round(target["calories"] * 0.33)),
                "protein_g": float(m.protein_g or 20),
                "fat_g": float(m.fat_g or 15),
                "carbs_g": float(m.carbs_g or 50),
                "tip": str(m.tip or ""),
            })
        # 不足三餐视为生成不完整，整日回落兜底
        return valid_meals if len(valid_meals) >= 3 else _fallback_day(day_index, target, avoid_set)
    except Exception:  # noqa: BLE001
        return _fallback_day(day_index, target, avoid_set)


def _serialize_plan(plan: MealPlanRow) -> dict[str, Any]:
    # 按天与 id 排序后分组，跳过软删条目；variety_count 统计去重食材种类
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


def plan_context(session: Session, user_id: int, use_fridge: bool = True) -> tuple[dict[str, Any], list[str]]:
    """读取生成方案所需的档案与冰箱食材（纯数据），由调用方短会话获取后关闭连接。"""
    from app.modules.assistant.memory_ops import profile_with_live_avoids

    prof = profile_with_live_avoids(session, user_id, ProfileService(session).get_profile(user_id))
    fridge_names = FridgeService(session).names(user_id=user_id) if use_fridge else []
    return prof, fridge_names


async def build_plan_draft(
    prof: dict[str, Any],
    fridge_names: list[str],
    plan_type: str = "day",
    *,
    preview: bool = False,
) -> dict[str, Any]:
    """根据已读取的纯数据生成方案草稿；LLM 执行期间不需要数据库会话。"""
    target = prof["daily_targets"]
    # 过敏原 + 忌口合并为硬约束，冰箱食材只作优先利用的软提示
    hard_constraints = [*prof["allergens"], *prof["avoid_foods"]]
    num_days = 7 if plan_type == "week" else 1
    # 各天之间无依赖，用 asyncio.gather 并行生成缩短等待
    day_results = await asyncio.gather(
        *[
            _generate_single_day(
                d, target, hard_constraints, prof["preferences"], fridge_names, prof["goal"]
            )
            for d in range(1, num_days + 1)
        ]
    )
    days = [
        {"day_index": meals[0]["day_index"] if meals else idx, "meals": meals}
        for idx, meals in enumerate(day_results, start=1)
    ]
    return {
        "plan_type": plan_type,
        "start_date": date.today().isoformat(),
        "goal": prof["goal"],
        "target": target,
        "summary_text": (
            f"基于您的档案目标（{prof['goal']} · 每日 {target['calories']} kcal）"
            f"生成的{'一周' if plan_type == 'week' else '今日'}膳食方案。"
        ),
        "variety_count": len({
            ing for day in days for meal in day["meals"] for ing in meal.get("ingredients") or []
        }),
        "days": days,
        # draft 标记供前端与确认卡识别这是未落库的预览
        "draft": True,
    }


def build_replace_draft(snapshot: dict[str, Any], reason: str = "换个口味") -> dict[str, Any]:
    """根据已拷贝的餐次快照生成替换草稿；LLM 期间不访问 ORM。"""
    hard_constraints = list(snapshot.get("hard_constraints") or [])
    draft = {
        "id": snapshot["id"],
        "day_index": snapshot["day_index"],
        "meal_type": snapshot["meal_type"],
        "dish_name": snapshot["dish_name"],
        "ingredients": list(snapshot.get("ingredients") or []),
        "calories": snapshot["calories"],
        "protein_g": snapshot["protein_g"],
        "fat_g": snapshot["fat_g"],
        "carbs_g": snapshot["carbs_g"],
        "tip": snapshot.get("tip") or "",
    }
    meal_type = str(draft["meal_type"])
    dish_name = str(draft["dish_name"])
    calories = float(draft["calories"] or 0)
    try:
        rep = invoke_structured(
            PlanReplaceOut,
            "你是营养师，按热量预算和忌口替换一道新菜。",
            f"原菜品：{dish_name}（{meal_type}，目标热量约 {calories:.0f} kcal）。"
            f"替换原因：{reason}。严禁包含：{hard_constraints or '无'}。",
            feature="meal_plan_replace",
            run_name="meal_plan.replace_preview",
        )
        draft.update({
            "dish_name": str(rep.dish_name or f"轻食替代餐（{meal_type}）"),
            "ingredients": list(rep.ingredients or ["时令蔬菜", "优质蛋白"]),
            "calories": float(rep.calories or calories),
            "protein_g": float(rep.protein_g or draft["protein_g"]),
            "fat_g": float(rep.fat_g or draft["fat_g"]),
            "carbs_g": float(rep.carbs_g or draft["carbs_g"]),
            "tip": str(rep.tip or "已按同热量预算替换"),
        })
    except Exception:  # noqa: BLE001
        # 模型不可用时给固定清淡替代表，保证预览仍可展示
        draft.update({
            "dish_name": f"清蒸鱼配时蔬（替代{dish_name}）",
            "ingredients": ["鲈鱼", "西兰花", "糙米"],
            "tip": "已按相近热量为您替换为高蛋白清淡餐",
        })
    blob = f"{draft['dish_name']} {' '.join(draft['ingredients'])}"
    if any(str(token).strip() and str(token).strip() in blob for token in hard_constraints):
        draft.update({
            "dish_name": f"清蒸时蔬（替代{dish_name}）",
            "ingredients": ["西兰花", "糙米", "豆腐"],
            "tip": "已避开过敏原和忌口",
        })
    draft["draft"] = True
    draft["before"] = {
        "dish_name": dish_name,
        "ingredients": list(snapshot.get("ingredients") or []),
    }
    return draft


class MealPlanService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def load_context(self, user_id: int, use_fridge: bool = True) -> tuple[dict[str, Any], list[str]]:
        return plan_context(self.session, user_id, use_fridge)

    async def preview_generate(
        self, user_id: int, plan_type: str = "day", use_fridge: bool = True
    ) -> dict[str, Any]:
        """只生成方案草稿，不写库。"""
        prof, fridge_names = self.load_context(user_id, use_fridge)
        # LLM 等待期间释放数据库连接
        self.session.commit()
        return await build_plan_draft(prof, fridge_names, plan_type, preview=True)

    def save_plan(self, user_id: int, draft: dict[str, Any]) -> dict[str, Any]:
        """确认后落库；保存前再按当前档案做过敏原/忌口校验。"""
        from app.modules.assistant.memory_ops import profile_with_live_avoids

        prof = profile_with_live_avoids(self.session, user_id, ProfileService(self.session).get_profile(user_id))
        hard = [x.strip() for x in [*prof["allergens"], *prof["avoid_foods"]] if str(x).strip()]
        days = draft.get("days") or []
        if not days:
            raise AppException("方案草稿为空，无法保存", code=40000, status_code=400)
        # 落库前最后一道硬约束校验：菜名与食材拼串逐一检查
        for day in days:
            for meal in day.get("meals") or []:
                blob = f"{meal.get('dish_name') or ''} {' '.join(meal.get('ingredients') or [])}"
                if any(token in blob for token in hard):
                    raise AppException("方案含过敏原或忌口，已拒绝保存", code=40000, status_code=400)
        plan = MealPlanRow(
            user_id=user_id,
            plan_type=str(draft.get("plan_type") or "day"),
            start_date=date.fromisoformat(str(draft.get("start_date") or date.today().isoformat())),
            goal=str(draft.get("goal") or prof["goal"]),
            target_json=json.dumps(draft.get("target") or prof["daily_targets"], ensure_ascii=False),
            summary_text=str(draft.get("summary_text") or ""),
        )
        self.session.add(plan)
        self.session.flush()
        # 一天三餐逐条落 MealPlanItemRow，day_index 缺省取所在天的下标
        for day in days:
            for m in day.get("meals") or []:
                self.session.add(
                    MealPlanItemRow(
                        plan_id=plan.id,
                        day_index=int(m.get("day_index") or day.get("day_index") or 1),
                        meal_type=str(m.get("meal_type") or "lunch"),
                        dish_name=str(m.get("dish_name") or "均衡家常套餐"),
                        ingredients_json=json.dumps(m.get("ingredients") or [], ensure_ascii=False),
                        calories=float(m.get("calories") or 0),
                        protein_g=float(m.get("protein_g") or 0),
                        fat_g=float(m.get("fat_g") or 0),
                        carbs_g=float(m.get("carbs_g") or 0),
                        tip=str(m.get("tip") or ""),
                    )
                )
        self.session.flush()
        self.session.refresh(plan)
        return _serialize_plan(plan)

    def get_latest(self, user_id: int) -> dict[str, Any] | None:
        # 取当前用户最近保存的一份方案，按主键倒序
        plan = self.session.scalar(
            select(MealPlanRow)
            .where(MealPlanRow.user_id == user_id, MealPlanRow.is_deleted.is_(False))
            .order_by(MealPlanRow.id.desc())
        )
        return _serialize_plan(plan) if plan else None

    def _owned_item(self, user_id: int, item_id: int) -> tuple[MealPlanItemRow, MealPlanRow]:
        # 先按 item_id 找到餐次，再沿 plan_id 回查方案校验归属，防止越权改他人餐次
        item = self.session.get(MealPlanItemRow, item_id)
        if item is None or item.is_deleted:
            raise AppException("方案餐次不存在", code=40400, status_code=404)
        plan = self.session.get(MealPlanRow, item.plan_id)
        if plan is None or plan.user_id != user_id:
            raise AppException("无权修改该方案", code=40300, status_code=403)
        return item, plan

    def load_replace_snapshot(self, user_id: int, item_id: int) -> dict[str, Any]:
        """读取换菜所需纯数据，调用方关闭会话后再调模型。"""
        from app.modules.assistant.memory_ops import profile_with_live_avoids

        item, _plan = self._owned_item(user_id, item_id)
        prof = profile_with_live_avoids(self.session, user_id, ProfileService(self.session).get_profile(user_id))
        return {
            "id": item.id,
            "day_index": item.day_index,
            "meal_type": item.meal_type,
            "dish_name": item.dish_name,
            "ingredients": json.loads(item.ingredients_json or "[]"),
            "calories": item.calories,
            "protein_g": item.protein_g,
            "fat_g": item.fat_g,
            "carbs_g": item.carbs_g,
            "tip": item.tip,
            "hard_constraints": [*prof["allergens"], *prof["avoid_foods"]],
        }

    def preview_replace(self, user_id: int, item_id: int, reason: str = "换个口味") -> dict[str, Any]:
        """只生成替换草稿，不改原餐次。"""
        snapshot = self.load_replace_snapshot(user_id, item_id)
        # 模型调用前先结束读事务，避免同步 LLM 等待期间占用数据库连接
        self.session.commit()
        return build_replace_draft(snapshot, reason)

    def apply_replace(self, user_id: int, item_id: int, draft: dict[str, Any]) -> dict[str, Any]:
        """确认后覆盖某一餐；写库前再次校验过敏原与忌口。"""
        item, _plan = self._owned_item(user_id, item_id)
        from app.modules.assistant.memory_ops import profile_with_live_avoids

        prof = profile_with_live_avoids(self.session, user_id, ProfileService(self.session).get_profile(user_id))
        hard = [x.strip() for x in [*prof["allergens"], *prof["avoid_foods"]] if str(x).strip()]
        dish = str(draft.get("dish_name") or "").strip()
        ingredients = [str(i).strip() for i in (draft.get("ingredients") or []) if str(i).strip()]
        blob = f"{dish} {' '.join(ingredients)}"
        if not dish or any(token in blob for token in hard):
            raise AppException("替换结果含过敏原或忌口，已拒绝保存", code=40000, status_code=400)
        item.dish_name = dish
        item.ingredients_json = json.dumps(ingredients, ensure_ascii=False)
        item.calories = float(draft.get("calories") or item.calories)
        item.protein_g = float(draft.get("protein_g") or item.protein_g)
        item.fat_g = float(draft.get("fat_g") or item.fat_g)
        item.carbs_g = float(draft.get("carbs_g") or item.carbs_g)
        item.tip = str(draft.get("tip") or item.tip or "")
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
