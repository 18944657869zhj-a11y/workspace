"""RAG 数据模型：父块 ORM 表 + 切分用的子块结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Integer, String, Text
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db import Base
from app.infra.tables import AuditMixin


class KbParentChunk(AuditMixin, Base):
    """知识库父块表：按章节存原文，子块命中后回这里取完整上下文。"""

    __tablename__ = "kb_parent_chunks"
    __table_args__ = {"comment": "知识库父块表"}

    id: Mapped[str] = mapped_column(String(64), primary_key=True, comment="父块ID（来源+章节哈希，幂等）")
    source: Mapped[str] = mapped_column(String(200), index=True, comment="来源文档名")
    section: Mapped[str] = mapped_column(String(300), comment="章节标题")
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="起始物理页码")
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="结束物理页码")
    content: Mapped[str] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), comment="章节正文（含表格 HTML）"
    )
    source_url: Mapped[str] = mapped_column(String(500), default="", comment="官方原件链接")


@dataclass(frozen=True)
class ChildChunk:
    """子块：进 Milvus 的检索单元，正文带章节路径，便于问句对齐。"""

    id: str
    text: str
    section: str
    source: str
    parent_id: str
    block_type: str = "text"
    format: str = "text"
    extra: dict[str, Any] = field(default_factory=dict)
