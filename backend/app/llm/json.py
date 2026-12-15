"""提示词 → 模型 → 文本 / JSON 的通用调用。

四种形态覆盖全项目：纯文本同步、文本流式、JSON、图片 + JSON。
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterator
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.llm.chat import get_chat_model, get_vision_model
from app.llm.trace import trace_config


def _escape_inner_quotes(text: str) -> str:
    """把正文里没转义的英文双引号转义掉。

    模型偶尔会用 "隐形盐" 这类英文引号做强调，直接 json.loads 会报
    Expecting ',' delimiter。结构引号（紧跟 { , : [ 或紧跟 : , } ]）保持原样，
    其余一律当成正文内容转义。
    """
    out: list[str] = []
    for i, ch in enumerate(text):
        if ch != '"':
            out.append(ch)
            continue
        prev = next((c for c in reversed(text[:i]) if not c.isspace()), "")
        nxt = next((c for c in text[i + 1 :] if not c.isspace()), "")
        out.append(ch if prev in "{[,:" or nxt in ":,}]" else '\\"')
    return "".join(out)


def parse_json(text: str) -> dict[str, Any]:
    """解析模型输出的 JSON，容忍 ```json 围栏和前后多余说明。"""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.+?)\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"LLM 输出不是 JSON：{text[:200]}")
    body = text[start : end + 1]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        # 正文里混了英文双引号，修一次再试；修不好就把原始错误抛出去
        return json.loads(_escape_inner_quotes(body))


def stream_text(system: str, user: str) -> Iterator[str]:
    """逐块吐出文本增量，供 SSE 边生成边展示。"""
    messages = [SystemMessage(system), HumanMessage(user)]
    for chunk in get_chat_model().stream(messages, config=trace_config("chat_stream")):
        text = chunk.text
        if text:
            yield text


def invoke_json(system: str, user: str) -> dict[str, Any]:
    messages = [SystemMessage(system), HumanMessage(user)]
    message = get_chat_model().invoke(messages, config=trace_config("chat_json"))
    return parse_json(message.text)


def invoke_vision_json(
    system: str, user: str, image_bytes: bytes, mime_type: str = "image/jpeg"
) -> dict[str, Any]:
    """图片 + 文本 → JSON（拍照识别、配料表解读、外卖单识别）。"""
    data_url = f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode()}"
    message = get_vision_model().invoke(
        [
            SystemMessage(system),
            HumanMessage(
                content=[
                    {"type": "text", "text": user},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ]
            ),
        ],
        config=trace_config("vision_json"),
    )
    return parse_json(message.text)
