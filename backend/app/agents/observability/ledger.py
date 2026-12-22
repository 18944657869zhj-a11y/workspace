"""决策账本（TurnLedger）：一次 turn 一条结构化记录，替代"按图节点名猜分支"。"""

# 阶段 1 先落骨架：字段与方案第九节一致，暂只填充头与意图段；
# 后续阶段由 understand / 写链路 / 守卫逐段补齐，观测失败不得影响主流程。
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class IntentSection:
    value: str = ""
    # source 是核心字段：区分判定来自 bert / qwen / llm / forced / sticky，未知时显式写 unknown。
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


def ledger_for_result(result: dict[str, Any]) -> dict[str, Any]:
    """从本轮图状态构造账本；任何异常都返回空字典，绝不影响回答。"""
    try:
        intent_value = str(result.get("intent") or result.get("active_workflow") or "")
        ledger = TurnLedger(
            user_id=int(result.get("user_id") or 0) or None,
            session_id=str(result.get("session_id") or ""),
            intent=IntentSection(
                value=intent_value,
                source=str(result.get("intent_source") or "unknown"),
            ),
        )
        return ledger.to_dict()
    except Exception:  # noqa: BLE001
        return {}
