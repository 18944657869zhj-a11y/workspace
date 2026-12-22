"""Milvus 向量库客户端：进程内懒加载单例。

为什么懒加载：拍照识别、营养计算是主功能，Milvus 没起来时后端也必须能跑；
只有真正用到知识问答才去连，连不上就抛业务异常，而不是让整个服务启动失败。

连接方式与 hm-insurance/agent-service 保持一致：
Ollama 嵌入模型产出 dense 向量，Milvus 内置 BM25（中文分词）产出 sparse 向量，
两路各查一批再由 RRF 融合，像「DRIs」「6000 步」「5g」这类词面特征也能被命中。
"""

from __future__ import annotations

import threading
from typing import Any

from langchain_milvus import BM25BuiltInFunction, Milvus
from langchain_ollama import OllamaEmbeddings

from app.core.config import get_settings
from app.llm.trace import observe_span, set_span_output

# 双重检查锁保护向量库单例的并发初始化
_lock = threading.Lock()


def _patch_as_list() -> None:
    """修 langchain-milvus 0.4.0 的 hybrid 检索只能查一次的问题。

    上游 `_as_list()` 对已经是 list 的入参直接返回本体，`_remove_forbidden_fields()`
    又拿它当容器原地 extend BM25 的输出字段，于是每查一次 `self._vector_field` 就多一个
    'sparse'：第二次查询变成 3 路请求配 2 个 weights，报 1100 invalid parameter。
    这里让 `_as_list()` 对 list 入参先拷贝一份；上游修复后（最新版仍是 0.4.0）这段可以删掉。
    """
    if getattr(Milvus._as_list, "_copied", False):
        return

    def _as_list(value):  # noqa: ANN001 - 与上游签名一致
        if not value:
            return []
        return list(value) if isinstance(value, list) else [value]

    _as_list._copied = True
    Milvus._as_list = staticmethod(_as_list)


_patch_as_list()
_embeddings: Any | None = None
_store: Milvus | None = None
_collection_name: str = ""


class _TracedEmbeddings:
    """给 Ollama 向量化套一层 Langfuse embedding span，不改向量结果。"""

    def __init__(self, inner: OllamaEmbeddings) -> None:
        self._inner = inner

    def embed_query(self, text: str) -> list[float]:
        settings = get_settings()
        with observe_span(
            "embed_query",
            as_type="embedding",
            input=text,
            metadata={"model": settings.embedding_model},
            model=settings.embedding_model,
        ) as span:
            vector = self._inner.embed_query(text)
            set_span_output(span, {"dim": len(vector)})
            return vector

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        settings = get_settings()
        with observe_span(
            "embed_documents",
            as_type="embedding",
            input={"count": len(texts)},
            metadata={"model": settings.embedding_model},
            model=settings.embedding_model,
        ) as span:
            vectors = self._inner.embed_documents(texts)
            set_span_output(span, {"count": len(vectors), "dim": len(vectors[0]) if vectors else 0})
            return vectors

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def warmup_embeddings() -> bool:
    """启动时加载嵌入模型，避免首轮检索再冷启动。"""
    try:
        get_embeddings().embed_query("热启动")
        return True
    except Exception as exc:  # noqa: BLE001
        from app.core.logging import get_logger

        get_logger("rag").warning("嵌入模型预热失败：%s", exc)
        return False


def get_embeddings() -> Any:
    """嵌入模型单例（Ollama 本地服务）。"""
    global _embeddings
    if _embeddings is None:
        settings = get_settings()
        _embeddings = _TracedEmbeddings(
            OllamaEmbeddings(
                model=settings.embedding_model,
                dimensions=settings.embedding_dim,
                base_url=settings.ollama_base_url,
            )
        )
    return _embeddings


def get_vector_store(collection_name: str | None = None) -> Milvus:
    """向量库单例。影子集合显式传名，防止评测误写在线集合。"""
    global _store, _collection_name
    target = collection_name or get_settings().milvus_collection
    if _store is not None and target != _collection_name:
        raise RuntimeError(f"当前进程已连接集合 {_collection_name}，不能再切换为 {target}")
    if _store is None:
        with _lock:
            if _store is None:
                settings = get_settings()
                _collection_name = target
                _store = Milvus(
                    embedding_function=get_embeddings(),
                    collection_name=target,
                    builtin_function=BM25BuiltInFunction(analyzer_params={"type": "chinese"}),
                    vector_field=["dense", "sparse"],
                    connection_args={"uri": settings.milvus_url, "db_name": settings.milvus_db},
                    auto_id=False,  # 主键用切分时算出的稳定 ID，重复入库不会产生重复片段
                )
    return _store


def close_vector_store() -> None:
    """释放连接（脚本退出、热重载时调用，避免连接泄漏）。"""
    global _store, _embeddings, _collection_name
    if _store is not None:
        _store.client.close()
        _store = None
    _collection_name = ""
    _embeddings = None
