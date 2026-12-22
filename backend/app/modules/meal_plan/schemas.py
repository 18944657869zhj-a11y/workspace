"""个性化膳食方案入参 / 出参校验。

其中 PlanDayOut / PlanReplaceOut 也是绑到 LLM 的结构化输出模型，字段名与提示词一致；
Field(description=...) 保持原样不改。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MealPlanGenerateIn(BaseModel):
    """生成/预览请求：plan_type 决定生成 1 天还是 7 天，use_fridge 控制是否优先利用库存。"""

    plan_type: Literal["day", "week"] = "day"
    use_fridge: bool = True


class MealReplaceIn(BaseModel):
    """换一餐的请求原因，透传给提示词。"""

    reason: str = Field(default="换个口味", max_length=100)


class MealPlanSaveIn(BaseModel):
    """确认保存的方案草稿，供 service.save_plan 按当前档案二次校验后落库。"""

    plan_type: Literal["day", "week"] = "day"
    start_date: str | None = None
    goal: str | None = None
    target: dict = Field(default_factory=dict)
    summary_text: str = ""
    days: list[dict] = Field(default_factory=list)


class MealPlanApplyReplaceIn(BaseModel):
    """确认应用替换的单餐草稿字段。"""

    dish_name: str = Field(min_length=1, max_length=100)
    ingredients: list[str] = Field(default_factory=list)
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    tip: str = ""


class PlanMealOut(BaseModel):
    """单餐的 LLM 结构化输出项。"""

    meal_type: Literal["breakfast", "lunch", "dinner"] | str = "lunch"
    dish_name: str = ""
    ingredients: list[str] = Field(default_factory=list)
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    tip: str = ""


class PlanDayOut(BaseModel):
    """单日三餐的 LLM 结构化输出。"""

    meals: list[PlanMealOut] = Field(default_factory=list)


class PlanReplaceOut(BaseModel):
    """单餐替换的 LLM 结构化输出。"""

    dish_name: str = ""
    ingredients: list[str] = Field(default_factory=list)
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    tip: str = ""
