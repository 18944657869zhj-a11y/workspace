"""膳食方案草稿缓存：预览后暂存，确认保存前取回。

膳识家方案 JSON 体积大，模型在确认卡回填时容易截断或漏传，因此把预览草稿按用户缓存，
渲染确认卡（hitl.enrich_interrupt）与归一化决策（service._normalize_decisions）时取回兜底。
"""

from __future__ import annotations

from typing import Any

from app.infra.cache import cache_get, cache_set


def plan_draft_key(user_id: int) -> str:
    # 按用户隔离缓存键，避免不同用户的方案草稿串号
    return f"asst_plan_draft:{user_id}"


def last_plan_draft(user_id: int) -> dict[str, Any] | None:
    # 必须带 days 才算有效草稿，否则视为缓存缺失
    data = cache_get(plan_draft_key(user_id))
    return data if isinstance(data, dict) and data.get("days") else None


def remember_plan_draft(user_id: int, draft: dict[str, Any]) -> None:
    # 仅缓存含 days 的完整草稿，TTL 1 小时，避免长期占用缓存与用到过期方案
    if isinstance(draft, dict) and draft.get("days"):
        cache_set(plan_draft_key(user_id), draft, ttl_sec=3600)
