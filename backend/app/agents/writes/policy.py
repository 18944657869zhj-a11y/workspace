"""写链路契约：理解槽位模型，以及无确认卡时的确认句兜底。"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field


class WriteExtract(BaseModel):
    """本轮写槽位：理解模型和确认卡共用这一份字段。"""

    action: str = ""  # 写动作名，空表示本轮不是写入
    name: str = ""  # 冰箱食材名或档案相关名称
    quantity: str = ""
    location: str = ""
    category: str = ""
    expiry_date: str = ""
    meal_type: str = ""
    meal_date: str = ""
    foods: list[dict[str, Any]] = Field(default_factory=list)
    dish_name: str = ""
    nickname: str = ""
    gender: str = ""
    age: int | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    activity_level: str = ""
    goal: str = ""
    allergens_add: list[str] = Field(default_factory=list)
    allergens_remove: list[str] = Field(default_factory=list)
    avoid_foods_add: list[str] = Field(default_factory=list)
    avoid_foods_remove: list[str] = Field(default_factory=list)
    preferences_add: list[str] = Field(default_factory=list)
    preferences_remove: list[str] = Field(default_factory=list)
    plan_type: str = ""  # day / week
    state: str = ""  # 冰箱删除：expired / expiring
    count: int | None = None  # 用户说的删除件数
    ask: str = ""  # 信息不够时的追问


# 短确认句（确认/好的/可以…）：去掉空白和标点后整句匹配。
_ACK = re.compile(r"^(确定|确认|好的|是的|可以|行|嗯|ok|OK|嗯嗯)$")


def is_ack_confirmation(text: str) -> bool:
    """用户短确认句：没有待确认卡时要明确回绝，不让模型编失败原因。"""
    ack = re.sub(r"[\s，。！？、,.!?~～]", "", (text or "").strip())
    return bool(_ACK.fullmatch(ack))
