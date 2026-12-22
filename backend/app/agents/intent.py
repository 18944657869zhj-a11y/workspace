"""意图路由兼容门面：真实判定在 understanding/resolver.py（resolve_turn）。

保留 resolve_intent / INTENTS / RouteResult 旧符号供既有调用方与评估脚本使用；
新链路请直接调用 resolve_turn，拿带 source/confidence/degraded 的 IntentDecision。
"""

from __future__ import annotations

from app.agents.understanding.classify import INTENTS, Intent, RouteResult
from app.agents.understanding.resolver import IntentDecision, resolve_turn

__all__ = ["INTENTS", "Intent", "RouteResult", "IntentDecision", "resolve_intent", "resolve_turn"]


def resolve_intent(
    message: str,
    forced: str | None = None,
    previous_workflow: str | None = None,
) -> str:
    """兼容接口：只返回意图字符串；完整决策请用 resolve_turn。"""
    return resolve_turn(
        message,
        forced=forced,
        previous_workflow=previous_workflow or "",
    ).intent
