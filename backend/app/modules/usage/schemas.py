"""功能使用记录接口入参 / 出参校验。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

# 已知功能的默认展示名称；前端传 feature_name 时以传入值为准
FEATURE_NAMES: dict[str, str] = {
    "meal_recognize": "拍照识餐",
    "label_check": "食查查",
    "what_to_eat": "吃什么呢",
    "cook_assistant": "烹饪助手",
    "blind_box": "抽卡盲盒",
    "fridge": "冰箱管家",
    "meal_plan": "膳食方案",
    "weekly_report": "营养周报",
    "assistant": "健康助手",
}

# 结果载荷上限：避免超长文本撑爆 MEDIUMTEXT 或拖慢列表接口
_MAX_PAYLOAD_CHARS = 120_000


class UsageRecordIn(BaseModel):
    """新增一条功能使用记录。"""

    feature_key: str = Field(min_length=1, max_length=40, description="功能标识")
    feature_name: str = Field(default="", max_length=30, description="功能展示名称，缺省按内置映射补齐")
    title: str = Field(default="", max_length=120, description="本次使用标题")
    summary: str = Field(default="", max_length=500, description="一句话结果摘要")
    payload: dict[str, Any] = Field(default_factory=dict, description="生成结果快照")
