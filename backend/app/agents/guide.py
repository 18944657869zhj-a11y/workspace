"""指南专科 Agent：create_agent + ask_guide。"""

from __future__ import annotations

from collections.abc import Sequence

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from app.agents.state import AssistantState
from app.llm.chat import get_chat_model

SYSTEM_PROMPT = (
    "你是膳识家健康助手，负责膳食指南与食品安全问答。"
    "必须先调用 ask_guide 工具获取依据，再根据工具结果用中文简洁回答；"
    "不要编造指南条文。若工具拒绝医疗问题，如实转告用户。"
)


def init_guide_agent(tools: Sequence[BaseTool]):
    return create_agent(
        get_chat_model(),
        list(tools),
        system_prompt=SYSTEM_PROMPT,
        state_schema=AssistantState,
        name="guide_agent",
    )
