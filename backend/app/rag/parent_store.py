"""父块存取：MySQL 存章节全文，子块命中后按 id 批量回查。"""

from __future__ import annotations

from typing import Any, Iterable

from sqlalchemy import delete, select

from app.infra.db import session_scope
from app.infra.tables import KbParentChunk
from app.rag.chunking import ParentChunk


def replace_parents(source: str, parents: Iterable[ParentChunk]) -> int:
    """整篇覆盖写入：先删该文档旧父块，再写新的，避免残留孤儿章节。"""
    rows = list(parents)
    with session_scope() as session:
        session.execute(delete(KbParentChunk).where(KbParentChunk.source == source))
        session.add_all(
            [
                KbParentChunk(
                    id=parent.id,
                    source=parent.source,
                    section=parent.section,
                    content=parent.content,
                    source_url=parent.source_url,
                )
                for parent in rows
            ]
        )
    return len(rows)


def get_parents(ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """按父块 id 批量取回；查不到的 id 直接缺席，调用方需兜底用子块正文。"""
    # 去重保序，避免同一父块 id 在批量 IN 查询里重复出现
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
