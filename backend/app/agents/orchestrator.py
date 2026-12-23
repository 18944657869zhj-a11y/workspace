"""对话编排入口：装配图并统一导出组图/判定/模型选择入口。

当前是单 agent 图（实现见 kernel/graph.py）；后续如果演进为多 agent 编排（子图注册、
路由分派、并行 agent、按 agent 选模型），都在本文件扩展，不改变 understanding/skills/writes/
safety/observability 各层职责边界。
"""

from __future__ import annotations

from typing import Any, Sequence

from langchain_core.tools import BaseTool

from app.agents.kernel.graph import GRAPH_CACHE, build_graph, turn_decision, turn_intent
from app.llm.chat import get_chat_model

# 与 kernel.graph 共用同一缓存字典；测试通过该名字清理缓存。
_GRAPH_CACHE = GRAPH_CACHE


def build_assistant_graph(tools: Sequence[BaseTool] | None = None, checkpointer: Any = None):
    """组图入口：单 agent 图（understand → safety_gate → prefetch → agent_model ⇄ agent_tools）。"""
    return build_graph(list(tools or []), checkpointer)


__all__ = [
    "build_assistant_graph",
    "get_chat_model",
    "turn_decision",
    "turn_intent",
    "_GRAPH_CACHE",
]
