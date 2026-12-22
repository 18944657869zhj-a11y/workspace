"""记餐数据访问：只碰 session，不含业务判断。

所有查询在 user_id 非 None 时附加归属条件；删除走 is_deleted + deleted_at 软删。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.infra.tables import Meal as MealRow
from app.infra.tables import MealItem as MealItemRow


class MealRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(
        self,
        meal_date: date,
        meal_type: str,
        source: str,
        items: list[dict[str, Any]],
        user_id: int | None = None,
    ) -> int:
        """写入一餐及其明细，返回新餐次 id。"""
        # 通过 ORM 关系一次性级联写入 MealItemRow，flush 后拿到自增 id
        meal = MealRow(
            user_id=user_id,
            meal_date=meal_date,
            meal_type=meal_type,
            source=source,
            items=[MealItemRow(**item) for item in items],
        )
        self.session.add(meal)
        self.session.flush()
        return meal.id

    def get_by_id(self, meal_id: int, user_id: int | None = None) -> MealRow | None:
        stmt = select(MealRow).where(MealRow.id == meal_id, MealRow.is_deleted.is_(False))
        if user_id is not None:
            stmt = stmt.where(MealRow.user_id == user_id)
        return self.session.scalar(stmt)

    def list_by_date(self, day: date, user_id: int | None = None) -> list[MealRow]:
        """某天未删除的餐次（含明细，按 id 升序）。"""
        stmt = select(MealRow).where(MealRow.meal_date == day, MealRow.is_deleted.is_(False))
        if user_id is not None:
            stmt = stmt.where(MealRow.user_id == user_id)
        return list(self.session.scalars(stmt.order_by(MealRow.id)).all())

    def list_range(self, start_date: date, end_date: date, user_id: int | None = None) -> list[MealRow]:
        """日期区间内未删除的餐次（含明细）。"""
        stmt = select(MealRow).where(
            MealRow.meal_date >= start_date,
            MealRow.meal_date <= end_date,
            MealRow.is_deleted.is_(False),
        )
        if user_id is not None:
            stmt = stmt.where(MealRow.user_id == user_id)
        # 历史列表按日期倒序、同日按 id 倒序，最新的排前
        return list(self.session.scalars(stmt.order_by(MealRow.meal_date.desc(), MealRow.id.desc())).all())

    def list_items_by_date(self, day: date, user_id: int | None = None) -> list[MealItemRow]:
        """某天所有未删除的餐食明细（跨餐次拉平，供营养汇总用）。"""
        stmt = (
            select(MealItemRow)
            .join(MealRow)
            .where(
                MealRow.meal_date == day,
                MealRow.is_deleted.is_(False),
                MealItemRow.is_deleted.is_(False),
            )
        )
        if user_id is not None:
            stmt = stmt.where(MealRow.user_id == user_id)
        return list(self.session.scalars(stmt).all())

    def soft_delete(self, meal_id: int, user_id: int | None = None) -> int:
        """逻辑删除，返回受影响行数（0 表示不存在或已删）。"""
        stmt = update(MealRow).where(MealRow.id == meal_id, MealRow.is_deleted.is_(False))
        if user_id is not None:
            stmt = stmt.where(MealRow.user_id == user_id)
        result = self.session.execute(stmt.values(is_deleted=True, deleted_at=func.now()))
        return result.rowcount
