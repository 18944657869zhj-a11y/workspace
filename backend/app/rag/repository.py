"""父块存取：MySQL 存章节全文，子块命中后按 id 批量回查。"""

from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import delete, select

from app.infra.db import session_scope
from app.rag.models import KbParentChunk


class ParentChunkRepository:
    """父块仓储：整篇覆盖写入，按 id 批量回查。"""

    def replace(self, source: str, parents: Iterable[KbParentChunk]) -> int:
        """整篇覆盖写入：先删该文档旧父块，再写新的，避免残留孤儿章节。"""
        rows = list(parents)
        with session_scope() as session:
            session.execute(delete(KbParentChunk).where(KbParentChunk.source == source))
            session.add_all(rows)
        return len(rows)

    def list_by_ids(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """按父块 id 批量取回；查不到的 id 直接缺席，调用方需兜底用子块正文。"""
        wanted = list(dict.fromkeys(ids))
        if not wanted:
            return {}
        with session_scope() as session:
            rows = session.execute(
                select(KbParentChunk).where(
                    KbParentChunk.id.in_(wanted), KbParentChunk.is_deleted.is_(False)
                )
            ).scalars()
            return {
                row.id: {
                    "section": row.section,
                    "content": row.content,
                    "source_url": row.source_url,
                }
                for row in rows
            }


def get_parents(ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """检索侧回查入口：保持原 parent_store.get_parents 的返回结构。"""
    return ParentChunkRepository().list_by_ids(ids)
