"""专科 create_agent 工厂：按目录注入该专科的查询工具和守卫写工具。"""

# orchestrator 按 SpecialistSpec 调用本工厂，生成可嵌入父图的 LangChain 专科子图。
# 这里统一模型、共享状态和 checkpoint 策略，避免各专科各自初始化造成上下文或确认语义不一致。
from __future__ import annotations

from collections.abc import Sequence

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from app.agents.state import AssistantState
from app.llm.chat import get_chat_model


def init_specialist_agent(
    name: str,
    system_prompt: str,
    tools: Sequence[BaseTool],
    *,
    inherit_checkpointer: bool = False,
):
    """创建单个专科 agent。父图有 checkpointer 时子图继承，确认卡才能跨轮续跑。"""
    # name 用于 LangGraph/LangChain 观测与消息命名；tools 已由目录裁剪并通过 live tool 代理。
    kwargs: dict = {}
    if inherit_checkpointer:
        # True 表示沿用父图 saver，不另建一份
        # 共享 saver 才能把专科内部 interrupt 的暂停位置纳入同一 thread 的恢复流程。
        kwargs["checkpointer"] = True
    # AssistantState 让子图读写父图的 user_id、session_id、intent 等共享键，而不是另起私有状态。
    return create_agent(
        get_chat_model(),
        list(tools),
        system_prompt=system_prompt,
        state_schema=AssistantState,
        name=name,
        **kwargs,
    )
