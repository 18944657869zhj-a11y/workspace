"""冰箱接口的请求模型。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class FridgeItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    quantity: str = Field(default="1 份", max_length=30)
    location: Literal["冷藏", "冷冻", "常温"] = "冷藏"
    expiry_date: date | None = None
    category: str = Field(default="其他", max_length=10)
    item_type: Literal["ingredient", "leftover"] = "ingredient"
    alias: str | None = Field(default=None, max_length=50)
    note: str | None = Field(default=None, max_length=200)
    production_date: date | None = None
    shelf_life_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("name", "quantity", "alias", "note", mode="before")
    @classmethod
    def strip_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def set_leftover_category(self):
        if self.item_type == "leftover":
            self.category = "剩菜"
        return self


class FridgeBatchIn(BaseModel):
    items: list[FridgeItemIn] = Field(min_length=1, max_length=50)


class FridgeBatchDeleteIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)
