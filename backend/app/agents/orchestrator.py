"""对话编排门面：按配置选择单 agent 新图或旧图（回滚开关），图实现在 kernel/graph.py。"""

from __future__ import annotations

from typing import Any, Sequence

from langchain_core.tools import BaseTool

from app.agents.kernel.graph import GRAPH_CACHE, build_graph, turn_decision, turn_intent
from app.agents.kernel.legacy_graph import build_legacy_graph
from app.core.config import get_settings

# 兼容旧测试：与 kernel.graph 共用同一缓存字典。
_GRAPH_CACHE = GRAPH_CACHE


def build_assistant_graph(tools: Sequence[BaseTool] | None = None, checkpointer: Any = None):
    """组图入口：默认单 agent 图；Settings.use_legacy_graph=true 时回退旧专科子图图。"""
    if get_settings().use_legacy_graph:
        return build_legacy_graph(tools, checkpointer)
    return build_graph(list(tools or []), checkpointer)


__all__ = ["build_assistant_graph", "turn_decision", "turn_intent", "_GRAPH_CACHE"]
