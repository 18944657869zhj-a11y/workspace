"""Langfuse 追踪：模型调用统一挂在一条 trace 上。

没配 key 时返回空 dict，调用方代码不用改、本地也照常跑；
配了 key 就能在 Langfuse 里看到每次调用的耗时、token 和完整提示词。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def _handler() -> Any | None:
    settings = get_settings()
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        return None
    # SDK 只从环境变量取 secret 和 host（回调类的入参只有 public_key），从 .env 同步过去
    os.environ["LANGFUSE_PUBLIC_KEY"] = settings.langfuse_public_key
    os.environ["LANGFUSE_SECRET_KEY"] = settings.langfuse_secret_key
    os.environ["LANGFUSE_BASE_URL"] = settings.langfuse_base_url
    try:
        from langfuse.langchain import CallbackHandler

        return CallbackHandler()
    except Exception as exc:  # noqa: BLE001
        # 观测不该拖垮主流程：Langfuse 挂了就退化成不记录
        logger.warning("Langfuse 初始化失败，本次不记录 trace：%s", exc)
        return None


def trace_config(run_name: str, **metadata: Any) -> dict[str, Any]:
    """Runnable 的 config 片段；没启用时是空 dict，直接展开也不影响调用。"""
    # 未启用 Langfuse 时返回空 dict，调用方 config=trace_config(...) 无需分支判断
    handler = _handler()
    if handler is None:
        return {}
    config: dict[str, Any] = {"callbacks": [handler], "run_name": run_name}
    if metadata:
        config["metadata"] = metadata
        config["tags"] = [f"{k}:{v}" for k, v in metadata.items() if v not in (None, "")]
    return config


def flush() -> None:
    """立即把队列里的 trace 推给 Langfuse（脚本/测试里用，服务进程退出会自动 flush）。"""
    if _handler() is None:
        return
    from langfuse import get_client

    get_client().flush()


@contextmanager
def observe_span(
    name: str,
    *,
    as_type: str = "span",
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    model: str | None = None,
) -> Iterator[Any]:
    """手工 span：挂到当前 LangChain/LangGraph trace 下。没配 Langfuse 时直接空跑。"""
    if _handler() is None:
        yield None
        return
    try:
        from langfuse import get_client

        kwargs: dict[str, Any] = {
            "name": name,
            "as_type": as_type,
            "input": input,
            "metadata": metadata,
        }
        if model:
            kwargs["model"] = model
        span_cm = get_client().start_as_current_observation(**kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Langfuse span 创建失败，本次不记录 %s：%s", name, exc)
        yield None
        return
    with span_cm as span:
        yield span


def set_span_output(span: Any, output: Any) -> None:
    """给手工 span 写输出；观测失败不影响主流程。"""
    if span is None:
        return
    try:
        span.update(output=output)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Langfuse span 更新失败：%s", exc)


def set_trace_metadata(**metadata: Any) -> None:
    """给当前 Langfuse trace 追加 metadata（如 decision 账本）；未启用/失败时静默忽略。"""
    if _handler() is None:
        return
    try:
        from langfuse import get_client

        get_client().update_current_trace(metadata={k: v for k, v in metadata.items() if v is not None})
    except Exception as exc:  # noqa: BLE001
        logger.debug("Langfuse trace metadata 更新失败：%s", exc)
