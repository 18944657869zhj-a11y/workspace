"""膳食方案工具：读取、预览、保存、换一餐。

预览类工具不落库，但 preview_meal_plan 会把草稿按用户缓存（tools.draft），
供后续确认卡与保存步骤取回；真正落库的 save_meal_plan / apply_replace_plan_item
由上层 guard_write 包确认卡，确认前不写库。
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.modules.meal_plan.service import MealPlanService
from app.tools.common import json_tool
from app.tools.draft import remember_plan_draft


def meal_plan_tools(session: Session, user_id: int) -> list[BaseTool]:
    @tool
    def latest_meal_plan() -> str:
        """读取最近一次已保存的膳食方案。"""
        return json_tool({"plan": MealPlanService(session).get_latest(user_id)})

    @tool
    async def preview_meal_plan(plan_type: str = "week", use_fridge: bool = True) -> str:
        """预览一日或一周膳食方案，不落库。"""
        data = await MealPlanService(session).preview_generate(
            user_id=user_id, plan_type=plan_type, use_fridge=use_fridge
        )
        # 预览结果暂存为草稿：确认卡回填和保存时都以这份草稿为准
        remember_plan_draft(user_id, data)
        return json_tool(data)

    @tool
    def save_meal_plan(draft: dict[str, Any]) -> str:
        """保存 preview_meal_plan 返回的完整草稿，必须原样包含 days。写入前需用户确认。"""
        return json_tool(MealPlanService(session).save_plan(user_id, draft))

    @tool
    def preview_replace_plan_item(item_id: int, reason: str = "换个口味") -> str:
        """预览替换方案中的某一餐，不落库。"""
        return json_tool(MealPlanService(session).preview_replace(user_id, item_id, reason))

    @tool
    def apply_replace_plan_item(item_id: int, draft: dict[str, Any]) -> str:
        """按 latest_meal_plan 返回的餐次 id 覆盖某一餐。写入前需用户确认。"""
        return json_tool(MealPlanService(session).apply_replace(user_id, item_id, draft))

    return [
        latest_meal_plan,
        preview_meal_plan,
        save_meal_plan,
        preview_replace_plan_item,
        apply_replace_plan_item,
    ]
