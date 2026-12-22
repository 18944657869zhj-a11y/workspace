"""多模态食物识别：图片 → 结构化识别结果。

只做这一件事，营养换算交给 recognize_flow 的下游节点；
模型调用统一走 app/llm（LangChain），这里不再持有 OpenAI 客户端。
_SYSTEM_PROMPT 为专科提示词，保持原样。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.llm.json import invoke_vision_json


class RecognizedFood(BaseModel):
    """识别模型输出的单条食物。"""

    name: str
    weight_g: float = Field(gt=0, description="克重估算")
    confidence: float = Field(default=0.5, ge=0, le=1)
    # 手动填写时的数量描述（如「2 份」）；图片识别不产出，保持空串
    note: str = ""


class VisionClient:
    """可注入 mock 用于测试：recognize() 是唯一入口。"""

    # 要求模型把菜拆成基础食材，便于后续直接匹配食材库营养表
    _SYSTEM_PROMPT = (
        "你是食物识别助手。分析用户上传的餐食图片。"
        "关键要求：把每道菜拆解成【基础食材】再输出，不要输出菜名。"
        "例如「番茄炒蛋」应输出 番茄 和 鸡蛋 两条；「青椒土豆丝」应输出 青椒 和 土豆。"
        "食材名请使用常见中文名（番茄、鸡蛋、大米、鸡胸肉、牛肉、土豆、西兰花等）。"
        "对每个食材给出：name（基础食材中文名）、weight_g（可食部分估算克重，整数）、confidence（0-1）。"
        "只输出 JSON，格式：{\"foods\": [{\"name\": \"...\", \"weight_g\": 100, \"confidence\": 0.9}]}，"
        "不要输出任何其他文字。"
    )

    def recognize(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> list[RecognizedFood]:
        """识别图片中的食物，返回结构化结果。"""
        data = invoke_vision_json(
            self._SYSTEM_PROMPT, "识别这张餐食图片里的基础食材。", image_bytes, mime_type
        )
        # 逐项校验模型输出，非法条目会抛 ValidationError 由上层兜底
        return [RecognizedFood.model_validate(item) for item in data.get("foods", [])]
