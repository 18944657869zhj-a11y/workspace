"""冰箱数据访问：只碰 session，不含业务判断。"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.infra.tables import FridgeItem as FridgeRow


class FridgeRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_active(self, user_id: int | None = None) -> list[FridgeRow]:
        """未删除的食材，按入库顺序。"""
        stmt = select(FridgeRow).where(FridgeRow.is_deleted.is_(False))
        if user_id is not None:
            stmt = stmt.where(FridgeRow.user_id == user_id)
        return list(self.session.scalars(stmt.order_by(FridgeRow.id)).all())

    def create(
        self,
        name: str,
        quantity: str,
        location: str,
        category: str,
        expiry_date: date,
        user_id: int | None = None,
    ) -> int:
        row = FridgeRow(
            user_id=user_id,
            name=name,
            quantity=quantity,
            location=location,
            category=category,
            expiry_date=expiry_date,
        )
        self.session.add(row)
        self.session.flush()
        return row.id

    def soft_delete(self, item_id: int, user_id: int | None = None) -> int:
        """逻辑删除，返回受影响行数。"""
        stmt = update(FridgeRow).where(FridgeRow.id == item_id, FridgeRow.is_deleted.is_(False))
        if user_id is not None:
            stmt = stmt.where(FridgeRow.user_id == user_id)
        result = self.session.execute(stmt.values(is_deleted=True, deleted_at=func.now()))
        return result.rowcount


def to_dict(row: FridgeRow) -> dict[str, Any]:
    """ORM → 普通 dict（时间统一转 ISO 字符串）。"""
    return {
        "id": row.id,
        "name": row.name,
        "quantity": row.quantity,
        "location": row.location,
        "category": row.category,
        "expiry_date": row.expiry_date.isoformat(),
        "added_at": row.added_at.date().isoformat() if row.added_at else None,
    }
