"""提示词 → 模型 → 文本 / 结构化结果的通用调用。

文本 JSON：优先 LangChain `with_structured_output`（官方结构化输出）；
失败再回落「纯文本 + parse_json」兜底。视觉路径仍用解析兜底（多模态 schema 不稳定）。
"""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Iterator
from typing import Any, TypeVar

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.llm.chat import get_chat_model, get_vision_model
from app.llm.trace import trace_config

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


def _escape_inner_quotes(text: str) -> str:
    """把正文里没转义的英文双引号转义掉。"""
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
        return json.loads(_escape_inner_quotes(body))


def stream_text(system: str, user: str, *, feature: str = "chat") -> Iterator[str]:
    """逐块吐出文本增量，供 SSE 边生成边展示。"""
    messages = [SystemMessage(system), HumanMessage(user)]
    for chunk in get_chat_model().stream(
        messages, config=trace_config("chat_stream", feature=feature)
    ):
        text = chunk.text
        if text:
            yield text


def _coerce_schema(schema: type[T], result: Any) -> T:
    if isinstance(result, schema):
        return result
    if isinstance(result, BaseModel):
        return schema.model_validate(result.model_dump())
    return schema.model_validate(result)


def invoke_structured(
    schema: type[T],
    system: str,
    user: str,
    *,
    feature: str = "chat",
) -> T:
    """官方 Structured Outputs；失败则文本调用 + parse_json + Pydantic 校验。"""
    messages = [SystemMessage(system), HumanMessage(user)]
    config = trace_config("chat_structured", feature=feature)
    try:
        bound = get_chat_model().with_structured_output(schema)
        return _coerce_schema(schema, bound.invoke(messages, config=config))
    except Exception as exc:  # noqa: BLE001
        logger.warning("structured_output 失败，回落 parse_json：%s", exc)
        message = get_chat_model().invoke(
            messages, config=trace_config("chat_json_fallback", feature=feature)
        )
        return schema.model_validate(parse_json(message.text))


async def ainvoke_structured(
    schema: type[T],
    system: str,
    user: str,
    *,
    feature: str = "chat",
) -> T:
    """invoke_structured 的异步版（膳食方案按天并行用）。"""
    messages = [SystemMessage(system), HumanMessage(user)]
    config = trace_config("chat_structured", feature=feature)
    try:
        bound = get_chat_model().with_structured_output(schema)
        return _coerce_schema(schema, await bound.ainvoke(messages, config=config))
    except Exception as exc:  # noqa: BLE001
        logger.warning("structured_output 失败，回落 parse_json：%s", exc)
        message = await get_chat_model().ainvoke(
            messages, config=trace_config("chat_json_fallback", feature=feature)
        )
        return schema.model_validate(parse_json(message.text))


def invoke_json(
    system: str,
    user: str,
    *,
    feature: str = "chat",
    schema: type[BaseModel] | None = None,
) -> dict[str, Any]:
    """需要稳定字段时传入 schema；否则仍走纯文本 JSON 解析。"""
    if schema is not None:
        return invoke_structured(schema, system, user, feature=feature).model_dump()
    messages = [SystemMessage(system), HumanMessage(user)]
    message = get_chat_model().invoke(
        messages, config=trace_config("chat_json", feature=feature)
    )
    return parse_json(message.text)


async def ainvoke_json(
    system: str,
    user: str,
    *,
    feature: str = "chat",
    schema: type[BaseModel] | None = None,
) -> dict[str, Any]:
    if schema is not None:
        return (await ainvoke_structured(schema, system, user, feature=feature)).model_dump()
    messages = [SystemMessage(system), HumanMessage(user)]
    message = await get_chat_model().ainvoke(
        messages, config=trace_config("chat_json", feature=feature)
    )
    return parse_json(message.text)


def invoke_vision_json(
    system: str,
    user: str,
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    *,
    feature: str = "vision",
) -> dict[str, Any]:
    # shortcut: 多模态 with_structured_output 在 DashScope 等提供商上不稳定，暂用文本 JSON + parse_json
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
        config=trace_config("vision_json", feature=feature),
    )
    return parse_json(message.text)
