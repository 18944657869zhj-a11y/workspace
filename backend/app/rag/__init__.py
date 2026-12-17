"""营养知识 RAG：官方 PDF → Markdown → 父子块入库 → 混合检索 → 带引用问答。"""

from __future__ import annotations

from app.rag.chunking import ChildChunk, ParentChunk, split_markdown
from app.rag.retriever import Hit, search, valid_refs
from app.rag.vector_store import close_vector_store, get_embeddings, get_vector_store

__all__ = [
    "ChildChunk",
    "Hit",
    "ParentChunk",
    "close_vector_store",
    "get_embeddings",
    "get_vector_store",
    "search",
    "split_markdown",
    "valid_refs",
]
