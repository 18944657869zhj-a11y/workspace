"""冰箱数据访问：只碰 session，不含业务判断。

所有写语句在 user_id 非 None 时都带归属条件，防止越权改删；删除统一走
is_deleted + deleted_at 软删，restore_many 按同一组 id 恢复。
"""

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
        expiry_date: date | None,
        item_type: str = "ingredient",
        alias: str | None = None,
        note: str | None = None,
        production_date: date | None = None,
        shelf_life_days: int | None = None,
        user_id: int | None = None,
    ) -> int:
        # flush 后即可拿到自增主键 id，返回给上层构造响应
        row = FridgeRow(
            user_id=user_id,
            name=name,
            quantity=quantity,
            location=location,
            category=category,
            expiry_date=expiry_date,
            item_type=item_type,
            alias=alias,
            note=note,
            production_date=production_date,
            shelf_life_days=shelf_life_days,
        )
        self.session.add(row)
        self.session.flush()
        return row.id

    def update(self, item_id: int, values: dict[str, Any], user_id: int | None = None) -> int:
        """更新一件库存，始终限制在当前用户范围内。"""
        stmt = update(FridgeRow).where(FridgeRow.id == item_id, FridgeRow.is_deleted.is_(False))
        if user_id is not None:
            stmt = stmt.where(FridgeRow.user_id == user_id)
        result = self.session.execute(stmt.values(**values))
        # 返回 rowcount，上层据此判断是否真的更新了记录
        return result.rowcount

    def soft_delete(self, item_id: int, user_id: int | None = None) -> int:
        """逻辑删除，返回受影响行数。"""
        return self.soft_delete_many([item_id], user_id=user_id)

    def soft_delete_many(self, item_ids: list[int], user_id: int | None = None) -> int:
        """批量逻辑删除，返回受影响行数。"""
        stmt = update(FridgeRow).where(
            FridgeRow.id.in_(item_ids), FridgeRow.is_deleted.is_(False)
        )
        if user_id is not None:
            stmt = stmt.where(FridgeRow.user_id == user_id)
        result = self.session.execute(stmt.values(is_deleted=True, deleted_at=func.now()))
        return result.rowcount

    def restore_many(self, item_ids: list[int], user_id: int | None = None) -> int:
        # 只恢复已软删的行，清掉 deleted_at 供回滚与「撤销删除」使用
        stmt = update(FridgeRow).where(FridgeRow.id.in_(item_ids), FridgeRow.is_deleted.is_(True))
        if user_id is not None:
            stmt = stmt.where(FridgeRow.user_id == user_id)
        result = self.session.execute(stmt.values(is_deleted=False, deleted_at=None))
        return result.rowcount


def to_dict(row: FridgeRow) -> dict[str, Any]:
    """ORM → 普通 dict（时间统一转 ISO 字符串）。"""
    # 新增列用 getattr 带默认值，兼容老库尚未补列的场景
    return {
        "id": row.id,
        "name": row.name,
        "quantity": row.quantity,
        "location": row.location,
        "category": row.category,
        "expiry_date": row.expiry_date.isoformat() if row.expiry_date else None,
        "item_type": getattr(row, "item_type", "ingredient"),
        "alias": getattr(row, "alias", None),
        "note": getattr(row, "note", None),
        "production_date": (
            row.production_date.isoformat() if getattr(row, "production_date", None) else None
        ),
        "shelf_life_days": getattr(row, "shelf_life_days", None),
        "added_at": row.added_at.date().isoformat() if row.added_at else None,
    }
