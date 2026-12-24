"""功能使用记录数据访问：只碰 session，不含业务判断。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.infra.tables import UsageRecord as UsageRecordRow


class UsageRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        *,
        user_id: int,
        feature_key: str,
        feature_name: str,
        title: str,
        summary: str,
        payload_json: str,
    ) -> UsageRecordRow:
        row = UsageRecordRow(
            user_id=user_id,
            feature_key=feature_key,
            feature_name=feature_name,
            title=title,
            summary=summary,
            payload_json=payload_json,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def list(
        self,
        *,
        user_id: int,
        feature_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[UsageRecordRow], int]:
        """按时间倒序分页返回未删除记录与总数。"""
        base = select(UsageRecordRow).where(
            UsageRecordRow.user_id == user_id,
            UsageRecordRow.is_deleted.is_(False),
        )
        if feature_key:
            base = base.where(UsageRecordRow.feature_key == feature_key)
        total = self.session.scalar(
            select(func.count()).select_from(base.subquery())
        ) or 0
        rows = list(
            self.session.scalars(
                base.order_by(UsageRecordRow.id.desc()).limit(limit).offset(offset)
            ).all()
        )
        return rows, int(total)

    def count_by_feature(self, user_id: int) -> dict[str, int]:
        """按功能统计未删除记录数，用于列表页筛选角标。"""
        stmt = (
            select(UsageRecordRow.feature_key, func.count(UsageRecordRow.id))
            .where(UsageRecordRow.user_id == user_id, UsageRecordRow.is_deleted.is_(False))
            .group_by(UsageRecordRow.feature_key)
        )
        return {str(key): int(count) for key, count in self.session.execute(stmt).all()}

    def get_by_id(self, record_id: int, user_id: int) -> UsageRecordRow | None:
        return self.session.scalar(
            select(UsageRecordRow).where(
                UsageRecordRow.id == record_id,
                UsageRecordRow.user_id == user_id,
                UsageRecordRow.is_deleted.is_(False),
            )
        )

    def soft_delete(self, record_id: int, user_id: int) -> int:
        stmt = (
            update(UsageRecordRow)
            .where(
                UsageRecordRow.id == record_id,
                UsageRecordRow.user_id == user_id,
                UsageRecordRow.is_deleted.is_(False),
            )
            .values(is_deleted=True, deleted_at=datetime.now())
        )
        return self.session.execute(stmt).rowcount
