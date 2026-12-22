"""用户健康档案入参 / 出参校验。

Field(description=...) 保持原样；这里补枚举别名与字段约束说明。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# 性别、活动强度、健康目标的合法取值，与 compute_daily_targets 的配置表对应
Gender = Literal["male", "female"]
ActivityLevel = Literal["sedentary", "light", "moderate", "active"]
GoalType = Literal["balanced", "fat_loss", "sugar_control", "three_highs", "pregnancy"]


class ProfileUpdateIn(BaseModel):
    """整份档案更新入参；数值范围限制避免算出离谱的营养目标。"""

    nickname: str | None = Field(default=None, min_length=1, max_length=50)
    gender: Gender = "female"
    age: int = Field(default=28, ge=10, le=100)
    height_cm: float = Field(default=165.0, ge=100, le=230)
    weight_kg: float = Field(default=58.0, ge=30, le=220)
    activity_level: ActivityLevel = "light"
    goal: GoalType = "balanced"
    allergens: list[str] = Field(default_factory=list, description="过敏原列表，如 ['花生', '牛奶']")
    avoid_foods: list[str] = Field(default_factory=list, description="忌口食材，如 ['香菜', '动物内脏']")
    preferences: list[str] = Field(default_factory=list, description="口味偏好，如 ['清淡', '少辣']")
