"""营养知识 RAG：文档切分 → 向量入库 → 混合检索 → 带引用问答。"""

from __future__ import annotations

from app.rag.chunking import Chunk, split_markdown
from app.rag.retriever import Hit, search, valid_refs
from app.rag.vector_store import close_vector_store, get_embeddings, get_vector_store

__all__ = [
    "Chunk",
    "Hit",
    "close_vector_store",
    "get_embeddings",
    "get_vector_store",
    "search",
    "split_markdown",
    "valid_refs",
]
