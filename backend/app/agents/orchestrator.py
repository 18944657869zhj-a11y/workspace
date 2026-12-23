"""对话编排门面：统一装配单 agent 图，图实现见 kernel/graph.py。"""

from __future__ import annotations

from typing import Any, Sequence

from langchain_core.tools import BaseTool

from app.agents.kernel.graph import GRAPH_CACHE, build_graph, turn_decision, turn_intent

# 兼容旧测试：与 kernel.graph 共用同一缓存字典。
_GRAPH_CACHE = GRAPH_CACHE


def build_assistant_graph(tools: Sequence[BaseTool] | None = None, checkpointer: Any = None):
    """组图入口：单 agent 图（understand → safety_gate → prefetch → agent_model ⇄ agent_tools）。"""
    return build_graph(list(tools or []), checkpointer)


__all__ = ["build_assistant_graph", "turn_decision", "turn_intent", "_GRAPH_CACHE"]
