"""膳食方案工具：读取、预览、保存、换一餐。

预览类工具不落库，但 preview_meal_plan 会把草稿按用户缓存（tools.draft），
供后续确认卡与保存步骤取回；真正落库的 save_meal_plan / apply_replace_plan_item
由上层 guard_write 包确认卡，确认前不写库。
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool

from app.infra.db import SessionProvider, open_session
from app.modules.meal_plan.service import (
    MealPlanService,
    build_plan_draft,
    build_replace_draft,
    plan_context,
)
from app.tools.common import json_tool
from app.tools.draft import remember_plan_draft


def meal_plan_tools(provider: SessionProvider, user_id: int) -> list[BaseTool]:
    @tool
    def latest_meal_plan() -> str:
        """读取最近一次已保存的膳食方案。"""
        with open_session(provider) as session:
            data = MealPlanService(session).get_latest(user_id)
        return json_tool({"plan": data})

    @tool
    async def preview_meal_plan(plan_type: str = "week", use_fridge: bool = True) -> str:
        """预览一日或一周膳食方案，不落库。"""
        # 短会话只读取档案/冰箱并转纯数据，LLM 生成期间不持有数据库连接
        with open_session(provider) as session:
            prof, fridge_names = plan_context(session, user_id, use_fridge)
        data = await build_plan_draft(prof, fridge_names, plan_type, preview=True)
        # 预览结果暂存为草稿：确认卡回填和保存时都以这份草稿为准
        remember_plan_draft(user_id, data)
        return json_tool(data)

    @tool
    def save_meal_plan(draft: dict[str, Any]) -> str:
        """保存 preview_meal_plan 返回的完整草稿，必须原样包含 days。写入前需用户确认。"""
        with open_session(provider) as session:
            data = MealPlanService(session).save_plan(user_id, draft)
        return json_tool(data)

    @tool
    def preview_replace_plan_item(item_id: int, reason: str = "换个口味") -> str:
        """预览替换方案中的某一餐，不落库。"""
        with open_session(provider) as session:
            snapshot = MealPlanService(session).load_replace_snapshot(user_id, item_id)
        return json_tool(build_replace_draft(snapshot, reason))

    @tool
    def apply_replace_plan_item(item_id: int, draft: dict[str, Any]) -> str:
        """按 latest_meal_plan 返回的餐次 id 覆盖某一餐。写入前需用户确认。"""
        with open_session(provider) as session:
            data = MealPlanService(session).apply_replace(user_id, item_id, draft)
        return json_tool(data)

    return [
        latest_meal_plan,
        preview_meal_plan,
        save_meal_plan,
        preview_replace_plan_item,
        apply_replace_plan_item,
    ]
