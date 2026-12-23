"""span 封装：统一 try/except 与空跑语义，复用 app.llm.trace.observe_span。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any


@contextmanager
def span(name: str, **metadata: Any) -> Iterator[Any]:
    """打开一个手工 span；未配置 Langfuse 时 yield None，观测失败也不影响主流程。"""
    cm = None
    try:
        from app.llm.trace import observe_span

        cleaned = {key: value for key, value in metadata.items() if value is not None}
        cm = observe_span(name, metadata=cleaned or None)
    except Exception:  # noqa: BLE001
        cm = None
    if cm is None:
        yield None
        return
    with cm as handle:
        yield handle


def annotate(handle: Any, values: dict[str, Any]) -> None:
    """补充 span metadata；失败静默忽略。"""
    if handle is None:
        return
    try:
        handle.update(metadata=values)
    except Exception:  # noqa: BLE001
        pass
