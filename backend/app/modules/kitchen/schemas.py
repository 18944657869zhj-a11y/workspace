"""厨房助手请求体与 LLM 结构化输出。

保留 Field(description=...) 原文不动；这里补各模型的用途与字段角色说明。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class RecipeReplaceIn(BaseModel):
    """换一道菜：只描述这道菜和它的上下文，不重生成整桌。"""

    dish_name: str = Field(..., description="要换掉的那道菜")
    meal_type: str = Field("午餐", description="早餐/午餐/晚餐/加餐")
    ingredients: str = Field("", description="原菜的食材，顿号分隔")
    avoid: list[str] = Field(default_factory=list, description="同餐已有菜名，避免换出重复")
    reason: str = Field("", description="换菜要求，如更清淡/更省事")


class DishReplaceOut(BaseModel):
    """换一换的结构化返回结果，供 invoke_structured 约束模型输出。"""

    name: str = ""
    ingredients: list[str] = Field(default_factory=list)
    amount: str = ""
    reason: str = ""
    time_min: int = 0
    calories: int = 0
    steps: list[str] = Field(default_factory=list)


class CookingStepOut(BaseModel):
    """烹饪流程中单个步骤：文本、预计分钟数与小贴士。"""

    text: str = ""
    minutes: int = 0
    tip: str = ""


class CookingStepsOut(BaseModel):
    """分步烹饪流程的整体结构化输出。"""

    dish: str = ""
    prep: list[str] = Field(default_factory=list)
    steps: list[CookingStepOut] = Field(default_factory=list)
    total_minutes: int = 0
