"""兼容导出：当前调用的 ContextVar 上下文已迁至 kernel/context.py。"""

from __future__ import annotations

from app.agents.kernel.context import bind_call, current_state, current_tools

__all__ = ["bind_call", "current_state", "current_tools"]
