"""记餐接口的请求模型。

MealItem 的营养字段由服务端按食材库换算填入，不接受模型自报的估算值。
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class MealItem(BaseModel):
    """单道菜的克重与营养快照。"""

    name: str
    category: str | None = None
    weight_g: float = 0
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    fiber_g: float = 0


class MealCreate(BaseModel):
    """记录一餐；source 区分识别录入、手动录入与复刻（recognition/manual/assistant/clone）。"""

    # 未指定日期时默认今天；meal_date 为 ISO 字符串，service 再转 date
    meal_date: str = Field(default_factory=lambda: date.today().isoformat())
    meal_type: str = "lunch"
    source: str = "recognition"
    items: list[MealItem] = []
