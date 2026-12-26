"""营养知识 RAG：启动时连接 Milvus，装配 pipeline / retriever。

导入本包不建连，避免单测和建表被 Milvus 拖住；真正连接放在 lifespan 的 init_rag()。
连接失败只告警，不阻断启动，第一次检索再重试。
向量库客户端在 vector_store.py，本文件只做装配和导出。
"""

from __future__ import annotations

from app.core.logging import get_logger
from app.rag import retriever
from app.rag.models import ChildChunk, KbParentChunk
from app.rag.pipeline import KnowledgePipeline, split_markdown
from app.rag.retriever import Hit, search, valid_refs
from app.rag.vector_store import (
    close_vector_store,
    get_embeddings,
    get_vector_store,
    warmup_embeddings,
)

logger = get_logger("rag")

pipeline: KnowledgePipeline | None = None


def init_rag() -> bool:
    """启动时连接 Milvus 并装配 pipeline。失败返回 False，不抛给 lifespan。"""
    global pipeline
    try:
        store = get_vector_store()
        pipeline = KnowledgePipeline(store)
        logger.info("Milvus 已连接，集合 %s", store.collection_name)
        return True
    except Exception as exc:  # noqa: BLE001
        pipeline = KnowledgePipeline()
        logger.warning("Milvus 启动连接失败，知识检索将在首次调用时重试：%s", exc)
        return False


def close_rag() -> None:
    """关闭 RAG 组件。"""
    global pipeline
    if pipeline is not None:
        pipeline.close()
        pipeline = None
    close_vector_store()


__all__ = [
    "ChildChunk",
    "Hit",
    "KbParentChunk",
    "close_rag",
    "close_vector_store",
    "get_embeddings",
    "get_vector_store",
    "init_rag",
    "pipeline",
    "retriever",
    "search",
    "split_markdown",
    "valid_refs",
    "warmup_embeddings",
]
