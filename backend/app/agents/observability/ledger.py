"""决策账本（TurnLedger）：一次 turn 一条结构化记录，替代"按图节点名猜分支"。"""

# 只产出观测，不参与决策；所有字段构造都在 try 内，账本失败不得影响回答。
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class IntentSection:
    value: str = ""
    # source 区分判定来自 boundary / chitchat / sticky / bert / qwen / llm / forced / default / fallback。
    source: str = "unknown"
    confidence: float | None = None
    reason: str = ""
    needs_rewrite: bool = False
    write_hint: str = ""


@dataclass
class TurnLedger:
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    user_id: int | None = None
    session_id: str = ""
    intent: IntentSection = field(default_factory=IntentSection)
    boundary: dict[str, Any] = field(default_factory=lambda: {"inject": False, "medical": False, "label": False})
    rewrite: dict[str, Any] = field(default_factory=lambda: {"changed": False, "ms": 0})
    degraded: dict[str, Any] = field(default_factory=lambda: {"flag": False, "detail": ""})
    skills: dict[str, Any] = field(default_factory=lambda: {"name": "", "tools": []})
    prefetch: dict[str, Any] = field(default_factory=lambda: {"tools": [], "ok": True, "ms": 0})
    agent: dict[str, Any] = field(default_factory=lambda: {"rounds": 0, "tool_calls": [], "ms": 0})
    card: dict[str, Any] | None = None
    commit: dict[str, Any] | None = None
    guard: dict[str, Any] = field(default_factory=lambda: {"claimed_without_commit": False, "prelude_leaked": False})
    ms: dict[str, Any] = field(default_factory=lambda: {"total": 0})

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def ledger_for_result(
    result: dict[str, Any],
    *,
    claimed_without_commit: bool = False,
    prelude_leaked: bool = False,
    commit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从本轮图状态构造账本；任何异常都返回空字典，绝不影响回答。"""
    try:
        decision = result.get("intent_decision")
        decision = decision if isinstance(decision, dict) else {}
        intent_value = str(
            decision.get("intent") or result.get("intent") or result.get("active_workflow") or ""
        )
        prefetch = result.get("prefetch")
        prefetch = prefetch if isinstance(prefetch, dict) else {}
        tool_calls = result.get("agent_tool_calls")
        ledger = TurnLedger(
            user_id=int(result.get("user_id") or 0) or None,
            session_id=str(result.get("session_id") or ""),
            intent=IntentSection(
                value=intent_value,
                source=str(decision.get("source") or result.get("intent_source") or "unknown"),
                confidence=decision.get("confidence"),
                reason=str(decision.get("reason") or ""),
                needs_rewrite=bool(decision.get("needs_rewrite") or False),
                write_hint=str(decision.get("write_hint") or ""),
            ),
            degraded={
                "flag": bool(decision.get("degraded") or False),
                "detail": str(decision.get("degraded_detail") or ""),
            },
            skills={
                "name": intent_value,
                "tools": list(result.get("skill_tools") or []),
            },
            prefetch={
                "tools": list(prefetch.get("tools") or []),
                "ok": bool(prefetch.get("ok", True)),
                "ms": int(prefetch.get("ms") or 0),
            },
            agent={
                "rounds": int(result.get("agent_rounds") or 0),
                "tool_calls": list(tool_calls) if isinstance(tool_calls, list) else [],
                "ms": 0,
            },
            commit=commit,
            guard={
                "claimed_without_commit": bool(claimed_without_commit),
                "prelude_leaked": bool(prelude_leaked),
            },
        )
        return ledger.to_dict()
    except Exception:  # noqa: BLE001
        return {}
