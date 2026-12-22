"""step 事件：在单节点内部补回阶段粒度（understand / prefetch / tool / card / commit）。

仅在 Settings.debug_assistant=true 时通过 LangGraph custom stream 推送；默认 no-op，
任何失败都必须吞掉，观测不得影响主流程。
"""

from __future__ import annotations

from typing import Any


def _enabled() -> bool:
    try:
        from app.core.config import get_settings

        return bool(getattr(get_settings(), "debug_assistant", False))
    except Exception:  # noqa: BLE001
        return False


def step(stage: str, **meta: Any) -> None:
    """发送一个 step 事件；未开启调试或不在图运行时为空操作。"""
    if not _enabled():
        return
    try:
        from langgraph.config import get_stream_writer

        writer = get_stream_writer()
        if writer is None:
            return
        writer({"type": "step", "stage": stage, **meta})
    except Exception:  # noqa: BLE001
        # 观测失败只丢一个事件，绝不影响回答或路由。
        pass
