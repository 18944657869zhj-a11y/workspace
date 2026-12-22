"""记餐业务：负责领域规则、历史查询、一键复刻与用户数据隔离。

所有读写都把 user_id 透传给 MealRepository；序列化与复刻都会跳过软删的餐食明细。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.modules.meals.repository import MealRepository
from app.modules.meals.schemas import MealCreate


def _serialize_meal(meal: Any) -> dict[str, Any]:
    # 输出时过滤 is_deleted 明细，保证删除的单品不会出现在营养统计里
    return {
        "meal_id": meal.id,
        "meal_date": meal.meal_date.isoformat(),
        "meal_type": meal.meal_type,
        "source": meal.source,
        "items": [
            {
                "name": item.name,
                "category": item.category,
                "weight_g": item.weight_g,
                "calories": item.calories,
                "protein_g": item.protein_g,
                "fat_g": item.fat_g,
                "carbs_g": item.carbs_g,
                "fiber_g": item.fiber_g,
            }
            for item in meal.items
            if not item.is_deleted
        ],
    }


class MealService:
    def __init__(self, session: Session) -> None:
        self.repo = MealRepository(session)

    def create(self, payload: MealCreate, user_id: int | None = None) -> int:
        # meal_date 以 ISO 字符串传入，落库前转成 date 对象
        return self.repo.create(
            meal_date=date.fromisoformat(payload.meal_date),
            meal_type=payload.meal_type,
            source=payload.source,
            items=[item.model_dump() for item in payload.items],
            user_id=user_id,
        )

    def today(self, user_id: int | None = None) -> list[dict[str, Any]]:
        return [_serialize_meal(m) for m in self.repo.list_by_date(date.today(), user_id=user_id)]

    def history(self, days: int = 7, user_id: int | None = None) -> list[dict[str, Any]]:
        end = date.today()
        # days 夹到 1~90，起止都含，故起点为 end - (days - 1)
        start = end - timedelta(days=max(1, min(days, 90)) - 1)
        return [_serialize_meal(m) for m in self.repo.list_range(start, end, user_id=user_id)]

    def clone_meal(
        self,
        meal_id: int,
        user_id: int,
        target_meal_type: str | None = None,
    ) -> int:
        """把某一餐的明细复制到今天，source 标记为 clone。"""
        src = self.repo.get_by_id(meal_id, user_id=user_id)
        if src is None:
            raise AppException("要复刻的餐食记录不存在", code=40400, status_code=404)
        # 只复制未删除的明细，不复用原 meal_date 与原 source
        items = [
            {
                "name": it.name,
                "category": it.category,
                "weight_g": it.weight_g,
                "calories": it.calories,
                "protein_g": it.protein_g,
                "fat_g": it.fat_g,
                "carbs_g": it.carbs_g,
                "fiber_g": it.fiber_g,
            }
            for it in src.items
            if not it.is_deleted
        ]
        return self.repo.create(
            meal_date=date.today(),
            meal_type=target_meal_type or src.meal_type,
            source="clone",
            items=items,
            user_id=user_id,
        )

    def delete(self, meal_id: int, user_id: int | None = None) -> bool:
        return self.repo.soft_delete(meal_id, user_id=user_id) > 0
