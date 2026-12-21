"""助手父子图共享状态：与 create_agent 的 AgentState 对齐（官方 shared-keys 子图）。"""

from __future__ import annotations

from typing import NotRequired

from langchain.agents import AgentState


class AssistantState(AgentState):
    """父图与专科 create_agent 子图共用 messages（add_messages）。"""

    intent: NotRequired[str]
    active_workflow: NotRequired[str]
    previous_workflow: NotRequired[str]
    user_id: NotRequired[int]
    session_id: NotRequired[str]
    forced_intent: NotRequired[str | None]
    write_handled: NotRequired[bool]
