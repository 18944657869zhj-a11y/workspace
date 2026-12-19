"""冰箱专科 Agent：create_agent + fridge_alerts。"""

from __future__ import annotations

from collections.abc import Sequence

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from app.agents.state import AssistantState
from app.llm.chat import get_chat_model

SYSTEM_PROMPT = (
    "你是膳识家冰箱助手。必须先调用 fridge_alerts 查询临期/过期预警，"
    "再把结果整理成简洁中文列表（名称、状态、剩余天数、位置）；"
    "没有预警时明确告知冰箱状态良好。不要编造库存。"
)


def init_fridge_agent(tools: Sequence[BaseTool]):
    return create_agent(
        get_chat_model(),
        list(tools),
        system_prompt=SYSTEM_PROMPT,
        state_schema=AssistantState,
        name="fridge_agent",
    )
