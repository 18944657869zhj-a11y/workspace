"""记餐工具：今日/历史饮食、营养换算、记餐复刻删除。

热量与三大营养素由服务端按食材库换算，不交给模型估算；
写操作（log_meal / clone_meal / delete_meal）由上层 guard_write 包确认卡，确认前不落库。
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool

from app.infra.db import SessionProvider, open_session
from app.modules.meals.schemas import MealCreate, MealItem
from app.modules.meals.service import MealService
from app.modules.assistant.memory_ops import profile_with_live_avoids
from app.modules.profile.service import ProfileService
from app.modules.recognize.service import RecognizeService
from app.tools.common import json_tool, parse_foods


def meal_tools(provider: SessionProvider, user_id: int) -> list[BaseTool]:
    @tool
    def meals_today() -> str:
        """查询今日三餐记录。"""
        with open_session(provider) as session:
            data = MealService(session).today(user_id=user_id)
        return json_tool({"meals": data})

    @tool
    def meals_history(days: int = 7) -> str:
        """查询近几天饮食记录。"""
        with open_session(provider) as session:
            data = MealService(session).history(days=days, user_id=user_id)
        return json_tool({"meals": data})

    @tool
    def analyze_manual_meal(foods: list[dict[str, Any]], meal_type: str = "lunch") -> str:
        """按菜名和克重换算营养，不入库。foods 每项需含 name、weight_g。"""
        result = RecognizeService.analyze_manual_meal(parse_foods(foods), meal_type=meal_type)
        return json_tool(result.model_dump())

    @tool
    def log_meal(foods: list[dict[str, Any]], meal_type: str = "lunch") -> str:
        """记录一餐。缺克重时不要调用。热量由服务端换算，写入前需用户确认。"""
        parsed = parse_foods(foods)
        # 缺克重时无法可靠换算热量，先退回要求补齐，不落库
        if any(item.weight_g <= 0 for item in parsed):
            return json_tool({"need_weight": True, "message": "请补充每道菜的克重后再记餐"})
        result = RecognizeService.analyze_manual_meal(parsed, meal_type=meal_type)
        items = []
        for food in result.foods:
            # 逐项把服务端换算出的营养写入 MealItem，避免模型自报数值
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
        with open_session(provider) as session:
            meal_id = MealService(session).create(
                MealCreate(meal_type=meal_type, source="assistant", items=items),
                user_id=user_id,
            )
            # 落库后对照档案的过敏原与忌口，把命中项随结果返回给助手提示用户
            profile = profile_with_live_avoids(session, user_id, ProfileService(session).get_profile(user_id))
        hits = [
            token
            for token in [*(profile.get("allergens") or []), *(profile.get("avoid_foods") or [])]
            if token and any(token in (food.name or "") for food in result.foods)
        ]
        return json_tool({"meal_id": meal_id, "summary": result.summary.model_dump(), "warnings": hits})

    @tool
    def clone_meal(meal_id: int, meal_type: str | None = None) -> str:
        """按 meals_today / meals_history 返回的 meal_id 复刻一餐。写入前需用户确认。"""
        with open_session(provider) as session:
            new_id = MealService(session).clone_meal(meal_id, user_id=user_id, target_meal_type=meal_type)
        return json_tool({"meal_id": new_id})

    @tool
    def delete_meal(meal_id: int) -> str:
        """按 meals_today / meals_history 返回的 meal_id 删除一餐。写入前需用户确认。"""
        with open_session(provider) as session:
            ok = MealService(session).delete(meal_id, user_id=user_id)
        return json_tool({"success": ok})

    return [
        meals_today,
        meals_history,
        analyze_manual_meal,
        log_meal,
        clone_meal,
        delete_meal,
    ]
