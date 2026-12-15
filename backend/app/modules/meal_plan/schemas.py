"""个性化膳食方案入参 / 出参校验。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MealPlanGenerateIn(BaseModel):
    plan_type: Literal["day", "week"] = "day"
    use_fridge: bool = True


class MealReplaceIn(BaseModel):
    reason: str = Field(default="换个口味", max_length=100)
