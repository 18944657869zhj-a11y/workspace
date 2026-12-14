"""多模态食物识别客户端封装（DashScope OpenAI 兼容模式）。

只做「图片 → 结构化识别结果（食材名 + 克重估算 + 置信度）」这一件事，
营养换算交给 recognize_flow 的下游节点。
"""

from __future__ import annotations

import base64
import json
import re

from openai import OpenAI
from pydantic import BaseModel, Field

from app.core.config import get_settings


class RecognizedFood(BaseModel):
    """识别模型输出的单条食物。"""

    name: str
    weight_g: float = Field(gt=0, description="克重估算")
    confidence: float = Field(default=0.5, ge=0, le=1)


class VisionClient:
    """多模态大模型客户端（可注入 mock 用于测试）。"""

    _SYSTEM_PROMPT = (
        "你是食物识别助手。分析用户上传的餐食图片，识别出图中所有食物/菜品。"
        "对每个食物给出：name（中文名称）、weight_g（估算克重，整数）、confidence（0-1 置信度）。"
        "只输出 JSON，格式：{\"foods\": [{\"name\": \"...\", \"weight_g\": 100, \"confidence\": 0.9}]}，"
        "不要输出任何其他文字。"
    )

    def __init__(self, client: OpenAI | None = None, model: str | None = None):
        settings = get_settings()
        self._client = client or OpenAI(
            api_key=settings.dashscope_api_key,
            base_url=settings.dashscope_base_url,
        )
        self._model = model or settings.vision_model

    def recognize(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> list[RecognizedFood]:
        """识别图片中的食物，返回结构化结果。"""
        data_url = f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode()}"
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": self._SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
        )
        content = response.choices[0].message.content or ""
        return self._parse(content)

    @staticmethod
    def _parse(content: str) -> list[RecognizedFood]:
        """解析模型输出：容忍 markdown 代码块包裹。"""
        text = content.strip()
        fenced = re.search(r"```(?:json)?\s*(.+?)\s*```", text, re.DOTALL)
        if fenced:
            text = fenced.group(1)
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            raise ValueError(f"识别结果不是 JSON：{content[:200]}")
        data = json.loads(text[start : end + 1])
        return [RecognizedFood.model_validate(item) for item in data.get("foods", [])]
