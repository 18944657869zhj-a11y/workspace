"""Milvus 向量库客户端：进程内懒加载单例。

为什么懒加载：拍照识别、营养计算是主功能，Milvus 没起来时后端也必须能跑；
只有真正用到知识问答才去连，连不上就抛业务异常，而不是让整个服务启动失败。

连接方式与 hm-insurance/agent-service 保持一致：
Ollama 嵌入模型产出 dense 向量，Milvus 内置 BM25（中文分词）产出 sparse 向量，
两路各查一批再由 RRF 融合，像「DRIs」「6000 步」「5g」这类词面特征也能被命中。
"""

from __future__ import annotations

import threading

from langchain_milvus import BM25BuiltInFunction, Milvus
from langchain_ollama import OllamaEmbeddings

from app.core.config import get_settings

_lock = threading.Lock()
_embeddings: OllamaEmbeddings | None = None
_store: Milvus | None = None


def get_embeddings() -> OllamaEmbeddings:
    """嵌入模型单例（Ollama 本地服务）。"""
    global _embeddings
    if _embeddings is None:
        settings = get_settings()
        _embeddings = OllamaEmbeddings(
            model=settings.embedding_model,
            dimensions=settings.embedding_dim,
            base_url=settings.ollama_base_url,
        )
    return _embeddings


def get_vector_store() -> Milvus:
    """向量库单例。首次调用才真正建立连接。"""
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                settings = get_settings()
                _store = Milvus(
                    embedding_function=get_embeddings(),
                    collection_name=settings.milvus_collection,
                    builtin_function=BM25BuiltInFunction(analyzer_params={"type": "chinese"}),
                    vector_field=["dense", "sparse"],
                    connection_args={"uri": settings.milvus_url, "db_name": settings.milvus_db},
                    auto_id=False,  # 主键用切分时算出的稳定 ID，重复入库不会产生重复片段
                )
    return _store


def close_vector_store() -> None:
    """释放连接（脚本退出、热重载时调用，避免连接泄漏）。"""
    global _store, _embeddings
    if _store is not None:
        _store.client.close()
        _store = None
    _embeddings = None
