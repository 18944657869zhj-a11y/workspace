"""冰箱接口的请求模型。"""

from __future__ import annotations

from pydantic import BaseModel


class FridgeItemIn(BaseModel):
    name: str
    quantity: str = "1 份"
    location: str = "冷藏"      # 冷藏 / 冷冻 / 常温
    expiry_date: str           # YYYY-MM-DD
    category: str = "其他"
