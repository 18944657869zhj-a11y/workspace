"""提示词 → 模型 → 文本 / 结构化结果的通用调用。

文本 JSON：优先 LangChain `with_structured_output`（官方结构化输出）；
失败再回落「纯文本 + parse_json」兜底。视觉路径仍用解析兜底（多模态 schema 不稳定）。
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterator
from typing import Any, TypeVar

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.core.logging import get_logger
from app.llm.chat import get_chat_model, get_fast_chat_model, get_vision_model
from app.llm.trace import trace_config

# 这些轻量特征走本机 Ollama 小模型（快、省云端额度）；其余走 DashScope 主模型
_FAST_FEATURES = frozenset({"assistant"})

logger = get_logger("llm")

T = TypeVar("T", bound=BaseModel)


def _chat_for(feature: str):
    return get_fast_chat_model() if feature in _FAST_FEATURES else get_chat_model()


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
    # 截掉前后多余说明，只保留第一个 { 到最后一个 } 之间的 JSON 主体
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
    run_name: str = "",
    temperature: float | None = None,
    seed: int | None = None,
    extra_options: dict[str, Any] | None = None,
) -> T:
    """官方 Structured Outputs；失败则文本调用 + parse_json + Pydantic 校验。

    temperature/seed/extra_options 显式传入时复制一份模型配置到本次调用（如意图分类用
    temperature=0 + 固定 seed + 单线程贪婪解码保证可复现），未传则沿用模型默认，不污染单例。
    """
    messages = [SystemMessage(system), HumanMessage(user)]
    # run_name 为追踪里的 observation 名称；不传时用通用名，调用方应传业务可读名。
    config = trace_config(run_name or "chat_structured", feature=feature)
    model = _chat_for(feature)
    updates: dict[str, Any] = {}
    if temperature is not None:
        updates["temperature"] = temperature
    if seed is not None:
        updates["seed"] = seed
    if extra_options:
        # 仅应用当前模型支持的字段：Ollama 支持 num_thread/top_k，OpenAI 兼容模型忽略其余。
        known = type(model).model_fields if hasattr(type(model), "model_fields") else {}
        updates.update({k: v for k, v in extra_options.items() if k in known})
    if updates:
        model = model.model_copy(update=updates)
    try:
        bound = model.with_structured_output(schema)
        return _coerce_schema(schema, bound.invoke(messages, config=config))
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s structured_output 失败，回落 parse_json：%s", run_name or feature, exc)
        message = model.invoke(
            messages, config=trace_config("chat_json_fallback", feature=feature)
        )
        return schema.model_validate(parse_json(message.text))


async def ainvoke_structured(
    schema: type[T],
    system: str,
    user: str,
    *,
    feature: str = "chat",
    run_name: str = "",
) -> T:
    """invoke_structured 的异步版（膳食方案按天并行用）。"""
    messages = [SystemMessage(system), HumanMessage(user)]
    config = trace_config(run_name or "chat_structured", feature=feature)
    try:
        bound = _chat_for(feature).with_structured_output(schema)
        return _coerce_schema(schema, await bound.ainvoke(messages, config=config))
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s structured_output 失败，回落 parse_json：%s", run_name or feature, exc)
        message = await _chat_for(feature).ainvoke(
            messages, config=trace_config("chat_json_fallback", feature=feature)
        )
        return schema.model_validate(parse_json(message.text))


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
