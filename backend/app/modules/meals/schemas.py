"""记餐接口的请求模型。"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class MealItem(BaseModel):
    name: str
    category: str | None = None
    weight_g: float = 0
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    fiber_g: float = 0


class MealCreate(BaseModel):
    meal_date: str = Field(default_factory=lambda: date.today().isoformat())
    meal_type: str = "lunch"
    source: str = "recognition"
    items: list[MealItem] = []
