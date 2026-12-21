"""助手会话记忆：Redis 只缓存最近窗口；全量原文以 MySQL 账本为准。

隔离键：assistant:session:{user_id}:{session_id} —— 必须同时含用户与会话，禁止只用 session_id。
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.infra.cache import cache_delete, cache_get, cache_set

# 进模型的最近窗口：约 12 轮；Redis TTL 只影响热缓存，不影响账本
_TTL_SEC = 60 * 60 * 24
_MAX_MESSAGES = 24  # user/assistant 交替，约 12 轮
_MAX_MEMORIES = 12

_DROP_SUMMARY = re.compile(
    r"^(你好|您好|嗨|哈喽|hello|hi|在吗|谢谢.*|多谢.*|感谢.*|再见|拜拜)[。.!！]*$",
    re.I,
)
_VOLATILE = re.compile(r"(冰箱|临期|过期|库存|今日热量|今天吃了)")
_MEDICAL = re.compile(r"(确诊|诊断|处方|开药|用药|癌症|肿瘤|化疗|手术)")
_REFUSE = "没法替代医生"


def session_key(user_id: int, session_id: str) -> str:
    sid = (session_id or "").strip()
    if not sid:
        raise ValueError("session_id 不能为空")
    return f"assistant:session:{int(user_id)}:{sid}"


def checkpoint_thread_id(user_id: int, session_id: str) -> str:
    return f"{int(user_id)}:{(session_id or '').strip()}"


def window_messages(messages: list[dict[str, Any]], limit: int = _MAX_MESSAGES) -> list[dict[str, Any]]:
    cleaned = [
        m
        for m in messages
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and m.get("content") is not None
    ]
    return cleaned[-limit:]


def load_session(user_id: int, session_id: str) -> dict[str, Any]:
    raw = cache_get(session_key(user_id, session_id))
    if not isinstance(raw, dict):
        return {"messages": [], "active_workflow": "", "previous_workflow": ""}
    messages = raw.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    return {
        "messages": window_messages(messages),
        "active_workflow": str(raw.get("active_workflow") or ""),
        "previous_workflow": str(raw.get("previous_workflow") or ""),
    }


def save_session(
    user_id: int,
    session_id: str,
    *,
    messages: list[dict[str, Any]],
    active_workflow: str = "",
    previous_workflow: str = "",
    ttl_sec: int = _TTL_SEC,
) -> None:
    cache_set(
        session_key(user_id, session_id),
        {
            "messages": window_messages(messages),
            "active_workflow": active_workflow or "",
            "previous_workflow": previous_workflow or "",
        },
        ttl_sec=ttl_sec,
    )


def clear_session(user_id: int, session_id: str) -> None:
    cache_delete(session_key(user_id, session_id))


def append_turn(
    history: list[dict[str, Any]],
    *,
    user_text: str,
    assistant_text: str,
) -> list[dict[str, Any]]:
    out = list(history)
    out.append({"role": "user", "content": user_text})
    out.append({"role": "assistant", "content": assistant_text})
    return out


def is_chitchat(text: str) -> bool:
    cleaned = re.sub(r"[\s，。！？、,.!?~～]", "", (text or "").strip())
    return bool(cleaned) and bool(_DROP_SUMMARY.match(cleaned))


def drop_from_summary(role: str, content: str) -> bool:
    text = (content or "").strip()
    if not text:
        return True
    if is_chitchat(text):
        return True
    if _REFUSE in text or _MEDICAL.search(text):
        return True
    if role == "assistant" and _VOLATILE.search(text):
        return True
    return False


def filter_messages_for_summary(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for item in messages:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")
        if drop_from_summary(role, content):
            continue
        kept.append({"role": role, "content": content})
    return kept


def needs_summary(message_count: int, window: int = _MAX_MESSAGES) -> bool:
    return message_count > window


def profile_safety_text(profile: dict[str, Any] | None) -> str:
    if not profile:
        return ""
    allergens = "、".join(profile.get("allergens") or []) or "无"
    avoid = "、".join(profile.get("avoid_foods") or []) or "无"
    goal = str(profile.get("goal") or "balanced")
    return f"用户健康档案（必须遵守）：目标={goal}；过敏原={allergens}；忌口={avoid}。"


def profile_preference_text(profile: dict[str, Any] | None) -> str:
    prefs = "、".join((profile or {}).get("preferences") or [])
    return f"口味偏好：{prefs}。" if prefs else ""


def memories_text(rows: list[dict[str, Any]], limit: int = _MAX_MEMORIES) -> str:
    lines = [
        f"- {item.get('kind')}: {item.get('content')}"
        for item in rows[:limit]
        if item.get("kind") and item.get("content")
    ]
    return "用户长期记忆：\n" + "\n".join(lines) if lines else ""


def today_text(today: date | None = None) -> str:
    day = today or date.today()
    return (
        f"今天是 {day.isoformat()}。"
        "用户说今天、明天、后天等相对日期时，必须按这个日期换算成 YYYY-MM-DD，"
        "禁止使用训练记忆或自行编造的年月日。"
    )


def pack_model_messages(
    *,
    window: list[dict[str, Any]],
    user_text: str,
    safety_text: str = "",
    summary: str = "",
    preference_text: str = "",
    memory_text: str = "",
) -> list[dict[str, str]]:
    """组装进模型的可见上下文：当天日期和安全项始终在，摘要/偏好按需附加。"""
    packed: list[dict[str, str]] = []
    blocks = [
        today_text(),
        *[part for part in (safety_text, summary and f"本会话更早摘要：{summary}", preference_text, memory_text) if part],
    ]
    packed.append({"role": "system", "content": "\n".join(blocks)})
    packed.extend({"role": m["role"], "content": str(m.get("content") or "")} for m in window_messages(window))
    packed.append({"role": "user", "content": user_text})
    return packed


def memory_conflicts_profile(content: str, profile: dict[str, Any] | None) -> bool:
    text = content or ""
    for word in [*(profile or {}).get("allergens", []), *(profile or {}).get("avoid_foods", [])]:
        token = str(word).strip()
        if token and token in text and re.search(rf"(喜欢|爱吃|常吃|想吃).{{0,6}}{re.escape(token)}", text):
            return True
    return False


def allow_memory_write(kind: str, content: str) -> bool:
    text = (content or "").strip()
    if not kind.strip() or not text:
        return False
    if _MEDICAL.search(text) or _VOLATILE.search(text):
        return False
    if drop_from_summary("user", text):
        return False
    return True
