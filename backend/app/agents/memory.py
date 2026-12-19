"""助手短期会话记忆：Redis（不可用则进程内 cache 降级）。

隔离键：assistant:session:{user_id}:{session_id} —— 必须同时含用户与会话，禁止只用 session_id。
"""

from __future__ import annotations

from typing import Any

from app.infra.cache import cache_delete, cache_get, cache_set

# 短期记忆：默认 24h；条数上限避免 prompt 膨胀
_TTL_SEC = 60 * 60 * 24
_MAX_MESSAGES = 40  # user/assistant 交替，约 20 轮


def session_key(user_id: int, session_id: str) -> str:
    sid = (session_id or "").strip()
    if not sid:
        raise ValueError("session_id 不能为空")
    return f"assistant:session:{int(user_id)}:{sid}"


def load_session(user_id: int, session_id: str) -> dict[str, Any]:
    raw = cache_get(session_key(user_id, session_id))
    if not isinstance(raw, dict):
        return {"messages": [], "active_workflow": "", "previous_workflow": ""}
    messages = raw.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    return {
        "messages": [m for m in messages if isinstance(m, dict) and m.get("role") and m.get("content") is not None],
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
    trimmed = messages[-_MAX_MESSAGES:]
    cache_set(
        session_key(user_id, session_id),
        {
            "messages": trimmed,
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
    return out[-_MAX_MESSAGES:]
