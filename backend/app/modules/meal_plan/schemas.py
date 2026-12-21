"""个性化膳食方案入参 / 出参校验。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MealPlanGenerateIn(BaseModel):
    plan_type: Literal["day", "week"] = "day"
    use_fridge: bool = True


class MealReplaceIn(BaseModel):
    reason: str = Field(default="换个口味", max_length=100)


class MealPlanSaveIn(BaseModel):
    plan_type: Literal["day", "week"] = "day"
    start_date: str | None = None
    goal: str | None = None
    target: dict = Field(default_factory=dict)
    summary_text: str = ""
    days: list[dict] = Field(default_factory=list)


class MealPlanApplyReplaceIn(BaseModel):
    dish_name: str = Field(min_length=1, max_length=100)
    ingredients: list[str] = Field(default_factory=list)
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    tip: str = ""


class PlanMealOut(BaseModel):
    meal_type: Literal["breakfast", "lunch", "dinner"] | str = "lunch"
    dish_name: str = ""
    ingredients: list[str] = Field(default_factory=list)
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    tip: str = ""


class PlanDayOut(BaseModel):
    meals: list[PlanMealOut] = Field(default_factory=list)


class PlanReplaceOut(BaseModel):
    dish_name: str = ""
    ingredients: list[str] = Field(default_factory=list)
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    tip: str = ""
