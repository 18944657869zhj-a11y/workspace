"""通用 LLM 客户端：文本/图片 → JSON。

qwen3.8-omni-flash 同时支持文本与图片，统一走 OpenAI 兼容接口。
供冰箱管家（清库存菜谱）、吃什么呢（菜谱生成）、配料解读、抽卡盲盒使用。
"""

from __future__ import annotations

import base64
import json
import re

from openai import OpenAI

from app.core.config import get_settings


class LLMClient:
    def __init__(self, client: OpenAI | None = None, model: str | None = None):
        settings = get_settings()
        self._client = client or OpenAI(
            api_key=settings.dashscope_api_key,
            base_url=settings.dashscope_base_url,
        )
        self._model = model or settings.vision_model

    def chat_json(self, system: str, user: str, image_bytes: bytes | None = None, mime_type: str = "image/jpeg") -> dict:
        """对话并解析 JSON 输出；模型输出容忍 markdown 代码块包裹。"""
        content: list[dict] | str
        if image_bytes:
            data_url = f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode()}"
            content = [{"type": "text", "text": user}, {"type": "image_url", "image_url": {"url": data_url}}]
        else:
            content = user
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        )
        text = response.choices[0].message.content or ""
        return self._parse_json(text)

    @staticmethod
    def _parse_json(text: str) -> dict:
        text = text.strip()
        fenced = re.search(r"```(?:json)?\s*(.+?)\s*```", text, re.DOTALL)
        if fenced:
            text = fenced.group(1)
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            raise ValueError(f"LLM 输出不是 JSON：{text[:200]}")
        return json.loads(text[start : end + 1])
