"""回答数字核验：从 runtime.ground_answer 迁入，行为默认不变（显式开关后续在阶段 4 定义）。"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import SystemMessage, ToolMessage


def ground_answer(answer: str, messages: list[Any]) -> str:
    """专科说完后核对关键数字是否来自本轮工具结果；对不上就改口，避免编造。"""
    text = (answer or "").strip()
    if not text:
        return text
    facts: list[str] = []
    # 可信数字来自工具原文和预取注入的"当前真实数据"，不采信模型自己的历史消息。
    for msg in messages:
        if isinstance(msg, ToolMessage):
            facts.append(msg.content if isinstance(msg.content, str) else str(msg.content))
        elif isinstance(msg, SystemMessage) and "当前真实数据" in str(msg.content):
            facts.append(str(msg.content))
    blob = "\n".join(facts)
    # 本轮没有可核对事实时无法判断数字来源，保留回答而不是误拦截纯文本内容。
    if not blob:
        return text
    claimed = set(re.findall(r"\d+(?:\.\d+)?", text))
    known = set(re.findall(r"\d+(?:\.\d+)?", blob))
    # 1/2/3/7/10 常出现在序号、天数、满分里，不当成编造数字
    extra = {n for n in claimed if n not in known and n not in {"1", "2", "3", "7", "10"}}
    # 只有出现额外数字且语义涉及热量/重量/库存时追加提醒，不自动改写用户看到的原答案。
    if extra and any(token in text for token in ("kcal", "千卡", "克", "热量", "库存")):
        return text + "\n\n（以上数字以系统查询结果为准，如有出入请再问一次。）"
    return text
