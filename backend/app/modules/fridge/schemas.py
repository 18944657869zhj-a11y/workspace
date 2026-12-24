"""冰箱接口的请求模型。

保留 Field(description=...) 原文不动；这里补字段取值约束与校验器的业务含义。
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.domain.fridge import DEFAULT_CATEGORY, normalize_fridge_category


class FridgeItemIn(BaseModel):
    """单件库存的入参；item_type 区分生鲜食材与剩菜熟食。"""

    name: str = Field(min_length=1, max_length=50)
    quantity: str = Field(default="1 份", max_length=30)
    # 存放位置限定三档，与拍照识别的归一值一致
    location: Literal["冷藏", "冷冻", "常温"] = "冷藏"
    expiry_date: date | None = None
    category: str = Field(default=DEFAULT_CATEGORY, max_length=10)
    # leftover 表示剩菜熟食，不参与菜谱食材推荐
    item_type: Literal["ingredient", "leftover"] = "ingredient"
    alias: str | None = Field(default=None, max_length=50)
    note: str | None = Field(default=None, max_length=200)
    production_date: date | None = None
    # 保质天数范围 1~3650 天，防止异常值推导出离谱的到期日
    shelf_life_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("name", "quantity", "alias", "note", mode="before")
    @classmethod
    def strip_text(cls, value):
        # 去掉首尾空白，避免模型或前端带入的空格影响匹配与展示
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def normalize_category(self):
        # 与拍照识别/前端共用字典：剩菜固定「剩菜」，旧说法归并，非法值回落「其他」
        self.category = normalize_fridge_category(self.category, self.item_type)
        return self


class FridgeBatchIn(BaseModel):
    """拍照草稿确认后的批量入库请求，单次最多 50 件。"""

    items: list[FridgeItemIn] = Field(min_length=1, max_length=50)


class FridgeBatchDeleteIn(BaseModel):
    """批量软删的真实库存 id 列表，单次最多 100 件。"""

    ids: list[int] = Field(min_length=1, max_length=100)
