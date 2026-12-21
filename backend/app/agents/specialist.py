"""专科 create_agent 工厂：查询工具自动放行。"""

from __future__ import annotations

from collections.abc import Sequence

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from app.agents.state import AssistantState
from app.llm.chat import get_chat_model

WRITE_TOOLS = (
    "patch_profile",
    "add_fridge_item",
    "update_fridge_item",
    "delete_fridge_item",
    "log_meal",
    "clone_meal",
    "delete_meal",
    "save_meal_plan",
    "apply_replace_plan_item",
    "save_weekly_report",
)

_WRITE_LABELS = {
    "patch_profile": "修改健康档案",
    "add_fridge_item": "向冰箱添加食材",
    "update_fridge_item": "更新冰箱食材",
    "delete_fridge_item": "删除冰箱食材",
    "log_meal": "记录一餐",
    "clone_meal": "复刻一餐",
    "delete_meal": "删除一餐",
    "save_meal_plan": "保存膳食方案",
    "apply_replace_plan_item": "替换方案中的一餐",
    "save_weekly_report": "保存营养周报",
}


def init_specialist_agent(
    name: str,
    system_prompt: str,
    tools: Sequence[BaseTool],
    *,
    inherit_checkpointer: bool = False,
):
    kwargs: dict = {}
    if inherit_checkpointer:
        kwargs["checkpointer"] = True
    return create_agent(
        get_chat_model(),
        list(tools),
        system_prompt=system_prompt,
        state_schema=AssistantState,
        name=name,
        **kwargs,
    )
