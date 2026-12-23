"""流式写轮策略：由“隐藏”改为“缓冲”，判定只读本轮决策，不重算意图。"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import SystemMessage, ToolMessage

from app.agents.writes.policy import is_write_turn


def buffer_write_turn(decision: dict[str, Any] | None, text: str) -> bool:
    """本轮是否需要按回合缓冲文本。

    触发条件：decision.write_hint 非空 OR is_write_turn(decision.intent, text)。
    write_hint 是模型在意图判定时一并给出的写动作提示；is_write_turn 是确定性 OR 兜底。
    """
    if not isinstance(decision, dict):
        return False
    intent = str(decision.get("intent") or "")
    if not intent:
        return False
    if str(decision.get("write_hint") or "").strip():
        return True
    return is_write_turn(intent, text)


def visible_stream_text(msg: Any) -> str:
    """只把用户能看的回答增量拿出来，工具调用和 ToolMessage 不往前端推。"""
    # 系统事实和工具结果可能含内部 id、提示词或检索结构，不能作为回答正文泄漏到 delta。
    if isinstance(msg, (ToolMessage, SystemMessage)):
        return ""
    # 带工具调用的 AIMessageChunk 属于模型内部决策阶段，等最终正文或确认卡再输出。
    if getattr(msg, "tool_call_chunks", None) or getattr(msg, "tool_calls", None):
        return ""
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        # 多模态消息块只抽文本部分并拼接，保持流式协议仍是纯字符串。
        parts = [p.get("text", "") if isinstance(p, dict) else str(p) for p in content]
        return "".join(parts)
    return ""

