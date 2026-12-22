"""查询预取兼容门面：声明式预取已迁至 skills/prefetch.py，保留旧导入口与旧图预取节点工厂。"""

from __future__ import annotations

from typing import Any

from app.agents.observability.events import step
from app.agents.skills.prefetch import load_intent_facts

__all__ = ["load_intent_facts", "make_load_node"]


def make_load_node(intent: str):
    """旧图（回滚开关）使用的按意图预取节点：绑当前工具和状态后再取事实。"""

    async def _load(state: dict[str, Any]) -> dict[str, Any]:
        from app.agents.kernel.context import bind_call, current_tools

        tools = current_tools()
        bind_call(state=dict(state), tools=tools)
        step("prefetch", intent=intent)
        return await load_intent_facts(intent, state, tools)

    return _load
