"""span 封装：统一 try/except 与空跑语义，复用 app.llm.trace.observe_span。

LangGraph 节点执行时 LangChain CallbackHandler 会创建节点 span（understand/prefetch/...），
但它没有把该 span 设为节点任务上下文里的 OTel current span，因此节点内手工 span 默认会
挂到 trace 根下（与节点 span 成为兄弟）。节点入口通过 trace_parent_from_config 把父节点
span 的 OTel context 存入 ContextVar，span() 打开时临时 attach，手工 span 便成为节点 span 的子项。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

# 从 LangGraph 节点 config 解析出的父节点 OTel context；未处于 Langfuse 节点上下文时为 None。
_PARENT_CTX: ContextVar[Any] = ContextVar("assistant_trace_parent_ctx", default=None)


def _parent_context_from_config(config: Any) -> Any:
    """从 LangGraph 节点 RunnableConfig 中取当前节点 span 的 OTel context；失败返回 None。"""
    try:
        callbacks = (config or {}).get("callbacks") if isinstance(config, dict) else getattr(config, "callbacks", None)
        parent_run_id = getattr(callbacks, "parent_run_id", None)
        if parent_run_id is None:
            return None
        handlers = list(getattr(callbacks, "handlers", None) or [])
        for handler in handlers:
            runs = getattr(handler, "_runs", None)
            if not isinstance(runs, dict):
                continue
            observation = runs.get(parent_run_id)
            otel_span = getattr(observation, "_otel_span", None)
            if otel_span is None:
                continue
            from opentelemetry import trace as otel_trace

            return otel_trace.set_span_in_context(otel_span)
    except Exception:  # noqa: BLE001
        return None
    return None


@contextmanager
def trace_parent_from_config(config: Any) -> Iterator[None]:
    """节点入口调用：设置当前节点的 OTel 父上下文，退出时恢复。"""
    ctx = _parent_context_from_config(config)
    if ctx is None:
        yield
        return
    token = _PARENT_CTX.set(ctx)
    try:
        yield
    finally:
        _PARENT_CTX.reset(token)


def current_trace_parent() -> Any:
    """当前节点父 OTel context（测试/诊断用）。"""
    return _PARENT_CTX.get()


@contextmanager
def span(name: str, **metadata: Any) -> Iterator[Any]:
    """打开一个手工 span；未配置 Langfuse 时 yield None，观测失败也不影响主流程。"""
    parent_ctx = _PARENT_CTX.get()
    otel_token = None
    if parent_ctx is not None:
        try:
            from opentelemetry import context as otel_context

            otel_token = otel_context.attach(parent_ctx)
        except Exception:  # noqa: BLE001
            otel_token = None
    cm = None
    try:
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
    finally:
        if otel_token is not None:
            try:
                from opentelemetry import context as otel_context

                otel_context.detach(otel_token)
            except Exception:  # noqa: BLE001
                pass


def annotate(handle: Any, values: dict[str, Any]) -> None:
    """补充 span metadata；失败静默忽略。"""
    if handle is None:
        return
    try:
        handle.update(metadata=values)
    except Exception:  # noqa: BLE001
        pass
