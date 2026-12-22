"""膳食方案草稿缓存：预览后暂存，确认保存前取回。"""

from __future__ import annotations

from typing import Any

from app.infra.cache import cache_get, cache_set


def plan_draft_key(user_id: int) -> str:
    return f"asst_plan_draft:{user_id}"


def last_plan_draft(user_id: int) -> dict[str, Any] | None:
    data = cache_get(plan_draft_key(user_id))
    return data if isinstance(data, dict) and data.get("days") else None


def remember_plan_draft(user_id: int, draft: dict[str, Any]) -> None:
    if isinstance(draft, dict) and draft.get("days"):
        cache_set(plan_draft_key(user_id), draft, ttl_sec=3600)
