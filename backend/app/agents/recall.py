"""会话摘要与长期记忆反思：失败只打日志，不阻断主回答。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.agents.memory import allow_memory_write, filter_messages_for_summary, memory_conflicts_profile
from app.core.logging import get_logger
from app.llm.json import invoke_json

logger = get_logger("assistant.recall")


class SummaryOut(BaseModel):
    summary: str = Field(default="", description="压缩后的会话摘要，只保留约束、决定和未完成问题")


class MemoryItem(BaseModel):
    kind: str = Field(description="taste / avoid / habit / other")
    content: str = Field(description="稳定事实短句")


class ReflectOut(BaseModel):
    write: bool = Field(default=False, description="是否值得写入长期记忆")
    items: list[MemoryItem] = Field(default_factory=list)


def summarize_session(previous_summary: str, older_messages: list[dict[str, Any]]) -> str:
    kept = filter_messages_for_summary(older_messages)
    if not kept and not previous_summary:
        return previous_summary
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in kept) or "（无新增可摘要内容）"
    try:
        data = invoke_json(
            "你在压缩一段健康助手会话。只保留用户约束、偏好、纠正、已接受或否定的建议、未完成问题、后续指代对象。"
            "不要写入寒暄、指南条文复述、冰箱瞬时状态、医疗结论。后出现的说法覆盖先前说法。输出 summary。",
            f"已有摘要：{previous_summary or '无'}\n待压缩对话：\n{transcript}",
            feature="assistant",
            schema=SummaryOut,
        )
        text = str(data.get("summary") or "").strip()
        return text or previous_summary
    except Exception as exc:  # noqa: BLE001
        logger.warning("会话摘要失败：%s", exc)
        return previous_summary


def reflect_memories(
    *,
    user_text: str,
    assistant_text: str,
    profile: dict[str, Any] | None,
) -> list[dict[str, str]]:
    try:
        data = invoke_json(
            "判断这轮对话是否包含跨会话仍成立的稳定偏好或事实。"
            "一次性问答、冰箱库存、今日饮食、医疗诊断用药都不要记。"
            "kind 只能是 taste/avoid/habit/other。没有值得记的就 write=false。",
            f"用户：{user_text}\n助手：{assistant_text}",
            feature="assistant",
            schema=ReflectOut,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("记忆反思失败：%s", exc)
        return []
    if not data.get("write"):
        return []
    out: list[dict[str, str]] = []
    for item in data.get("items") or []:
        kind = str(item.get("kind") or "").strip()
        content = str(item.get("content") or "").strip()
        if kind not in {"taste", "avoid", "habit", "other"}:
            continue
        if not allow_memory_write(kind, content):
            continue
        if memory_conflicts_profile(content, profile):
            continue
        out.append({"kind": kind, "content": content[:255]})
    return out
