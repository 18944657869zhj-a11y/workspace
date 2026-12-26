"""决策账本（TurnLedger）：一次 turn 一条结构化记录，替代"按图节点名猜分支"。

只产出观测，不参与决策；所有字段构造都在 try 内，账本失败不得影响回答。
本轮过程信息（卡片/提交/起始时间）放在 ContextVar，随 runtime 一次调用生命周期有效。
"""

from __future__ import annotations

import time
import uuid
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from typing import Any

from langchain_core.messages import HumanMessage

from app.core.logging import get_logger

logger = get_logger("turn")

# 本轮观测上下文：started 用于 ms.total；card/commit 由写链路 best-effort 写入。
_TURN_OBS: ContextVar[dict[str, Any]] = ContextVar("assistant_turn_obs", default={})


def reset_turn_observability() -> None:
    """每次 runtime 入口开始时重置本轮观测上下文。"""
    try:
        _TURN_OBS.set({"started": time.perf_counter(), "card": None, "commit": None})
    except Exception:  # noqa: BLE001
        pass


def _obs() -> dict[str, Any]:
    try:
        data = _TURN_OBS.get()
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def elapsed_turn_ms() -> int:
    try:
        started = _obs().get("started")
        return int(round((time.perf_counter() - float(started)) * 1000)) if started else 0
    except Exception:  # noqa: BLE001
        return 0


def note_card(name: str, rows: list[dict[str, Any]], *, debug: bool = False) -> None:
    """记录本轮确认卡信息；debug=False 只记 keys，不记参数值。"""
    try:
        keys = sorted({key for row in rows[:1] for key in row.keys()}) if rows else []
        card: dict[str, Any] = {"name": name, "rows": len(rows), "keys": keys}
        if debug:
            card["values"] = rows
        data = _obs()
        if data:
            data["card"] = card
    except Exception:  # noqa: BLE001
        pass


def note_commit(decision: str, name: str, result: Any) -> None:
    """记录本轮写提交决策（approve/edit/reject 与结果），仅观测。"""
    try:
        data = _obs()
        if data:
            data["commit"] = {"decision": decision, "name": name, "result": result}
    except Exception:  # noqa: BLE001
        pass


def ledger_summary(ledger: dict[str, Any]) -> str:
    """把回合账本收成终端一行：意图、来源、工具、是否降级、总耗时。"""
    intent = ledger.get("intent") if isinstance(ledger.get("intent"), dict) else {}
    skills = ledger.get("skills") if isinstance(ledger.get("skills"), dict) else {}
    agent = ledger.get("agent") if isinstance(ledger.get("agent"), dict) else {}
    degraded = ledger.get("degraded") if isinstance(ledger.get("degraded"), dict) else {}
    ms = ledger.get("ms") if isinstance(ledger.get("ms"), dict) else {}
    tools = skills.get("tools") or agent.get("tool_calls") or []
    if isinstance(tools, list):
        tool_text = ",".join(str(item) for item in tools[:6]) or "-"
    else:
        tool_text = str(tools)
    return (
        f"intent={intent.get('value') or '-'} source={intent.get('source') or '-'} "
        f"tools={tool_text} degraded={bool(degraded.get('flag'))} {int(ms.get('total') or 0)}ms"
    )


def publish_ledger(ledger: dict[str, Any]) -> None:
    """账本写入点 2/3：结构化日志 + Langfuse trace metadata。失败静默忽略。"""
    if not isinstance(ledger, dict) or not ledger:
        return
    try:
        logger.info("%s", ledger_summary(ledger))
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.llm.trace import set_trace_metadata

        set_trace_metadata(decision=ledger)
    except Exception:  # noqa: BLE001
        pass


@dataclass
class IntentSection:
    value: str = ""
    # source 区分判定来自 boundary / chitchat / sticky / bert / qwen / llm / default / fallback。
    source: str = "unknown"
    confidence: float | None = None
    reason: str = ""
    write_hint: str = ""


@dataclass
class TurnLedger:
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    user_id: int | None = None
    session_id: str = ""
    turn: int = 0
    intent: IntentSection = field(default_factory=IntentSection)
    boundary: dict[str, Any] = field(default_factory=lambda: {"inject": False, "medical": False, "label": False})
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
        obs = _obs()
        messages = result.get("messages") or []
        decision = result.get("intent_decision")
        decision = decision if isinstance(decision, dict) else {}
        intent_value = str(
            decision.get("intent") or result.get("intent") or result.get("active_workflow") or ""
        )
        source = str(decision.get("source") or result.get("intent_source") or "unknown")
        prefetch = result.get("prefetch")
        prefetch = prefetch if isinstance(prefetch, dict) else {}
        tool_calls = result.get("agent_tool_calls")
        # 提交信息优先级：调用方传入（由 ToolMessage 提取）> 本轮写链路 ContextVar 记录。
        commit_info = commit if commit is not None else obs.get("commit")
        if isinstance(commit_info, dict) and "decision" not in commit_info:
            # ToolMessage 路径只能判断已提交/取消；决策类型未知记为 "commit"/"cancel"
            commit_info = {
                "decision": "approve" if commit_info.get("committed") else "reject",
                "name": commit_info.get("name") or "",
                "result": commit_info.get("result"),
            }
        ledger = TurnLedger(
            user_id=int(result.get("user_id") or 0) or None,
            session_id=str(result.get("session_id") or ""),
            turn=sum(1 for msg in messages if isinstance(msg, HumanMessage)),
            intent=IntentSection(
                value=intent_value,
                source=source,
                confidence=decision.get("confidence"),
                reason=str(decision.get("reason") or ""),
                write_hint=str(decision.get("write_hint") or ""),
            ),
            boundary={
                "inject": False,
                "medical": intent_value == "refuse_or_handoff" and source == "boundary",
                "label": intent_value == "label" and source == "boundary",
            },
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
                "ms": int(result.get("agent_ms") or 0),
            },
            card=obs.get("card") if obs.get("card") else None,
            commit=commit_info if isinstance(commit_info, dict) else None,
            guard={
                "claimed_without_commit": bool(claimed_without_commit),
                "prelude_leaked": bool(prelude_leaked),
            },
            ms={"total": elapsed_turn_ms()},
        )
        return ledger.to_dict()
    except Exception:  # noqa: BLE001
        return {}
