"""Langfuse 追踪：模型调用统一挂在一条 trace 上。

没配 key 时返回空 dict，调用方代码不用改、本地也照常跑；
配了 key 就能在 Langfuse 里看到每次调用的耗时、token 和完整提示词。
"""

from __future__ import annotations

import logging
import os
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
    handler = _handler()
    if handler is None:
        return {}
    config: dict[str, Any] = {"callbacks": [handler], "run_name": run_name}
    if metadata:
        config["metadata"] = metadata
    return config


def flush() -> None:
    """立即把队列里的 trace 推给 Langfuse（脚本/测试里用，服务进程退出会自动 flush）。"""
    if _handler() is None:
        return
    from langfuse import get_client

    get_client().flush()
