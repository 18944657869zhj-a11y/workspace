"""step 事件与调试开关：在单节点内部补回阶段粒度（understand / prefetch / tool / card / commit）。

仅 Settings.debug_assistant=true 或本轮请求 debug=True 时通过 LangGraph custom stream 推送；
默认 no-op，任何失败都必须吞掉，观测不得影响主流程。
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

# 请求级 debug 覆盖（None=沿用 Settings.debug_assistant；True=本轮强制开启）
_DEBUG_OVERRIDE: ContextVar[bool | None] = ContextVar("assistant_debug", default=None)


@contextmanager
def debug_scope(enabled: bool = False) -> Iterator[None]:
    """请求级 debug 作用域：仅在 enabled=True 时覆盖为开启，退出后恢复。"""
    token = _DEBUG_OVERRIDE.set(True if enabled else None)
    try:
        yield
    finally:
        _DEBUG_OVERRIDE.reset(token)


def is_debug() -> bool:
    """当前是否处于调试模式（请求覆盖优先，其次 Settings.debug_assistant）。"""
    try:
        override = _DEBUG_OVERRIDE.get()
        if override is not None:
            return bool(override)
        from app.core.config import get_settings

        return bool(getattr(get_settings(), "debug_assistant", False))
    except Exception:  # noqa: BLE001
        return False


def _enabled() -> bool:
    return is_debug()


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


async def iter_with_debug(stream, enabled: bool = False):
    """异步流包装：本轮请求 debug=True 时在图执行期间开启 step 事件，结束后恢复。"""
    token = _DEBUG_OVERRIDE.set(True if enabled else None)
    try:
        async for item in stream:
            yield item
    finally:
        _DEBUG_OVERRIDE.reset(token)
