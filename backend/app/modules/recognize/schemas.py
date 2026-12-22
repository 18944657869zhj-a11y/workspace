"""无图直接填：用户手填的整餐入参。

与拍照识别共用同一套匹配、换算与评分，这里只描述前端表单能提供的最少信息。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ManualFoodItem(BaseModel):
    """一条手填食物。"""

    # weight_g 为总分量；ingredients 提供时按分隔符拆开并均摊克重
    name: str = Field(min_length=1, max_length=50, description="食品名称")
    weight_g: float = Field(gt=0, le=5000, description="总分量（可食部克重）")
    quantity: str = Field(default="", max_length=20, description="数量描述，如「2」")
    unit: str = Field(default="", max_length=10, description="单位，如「份」")
    ingredients: str = Field(
        default="", max_length=200, description="主要食材，多个用顿号分隔，如「番茄、鸡蛋」"
    )


class ManualMealIn(BaseModel):
    """一整餐的手填内容。"""

    meal_type: str = Field(default="lunch", max_length=20)
    people_count: int = Field(default=1, ge=1, le=20)
    foods: list[ManualFoodItem] = Field(default_factory=list, min_length=1, max_length=20)
