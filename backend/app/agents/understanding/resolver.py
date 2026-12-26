"""意图判定总入口 resolve_turn：硬边界 → 寒暄整句 → 一次主模型理解。

全仓对需求意图的唯一判定入口；结果带 source/confidence/degraded 写入账本，下游只读不重算。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from app.agents.memory import is_chitchat
from app.agents.understanding.boundary import boundary_intent, is_medical
from app.agents.understanding.understand import (
    sanitize_intent,
    sanitize_write_action,
    understand_turn,
)
from app.agents.writes.contract import WRITE_FLOWS
from app.agents.writes.policy import WriteExtract

# 未完成写草稿只作为理解模型的上下文，不再用正则把意图拉回。
_DRAFT_INTENT = {
    "patch_profile": "profile",
    "add_fridge_item": "fridge_status",
    "update_fridge_item": "fridge_status",
    "delete_fridge_item": "fridge_status",
    "log_meal": "meals",
    "clone_meal": "meals",
    "delete_meal": "meals",
    "preview_meal_plan": "meal_plan",
    "save_meal_plan": "meal_plan",
    "apply_replace_plan_item": "meal_plan",
    "save_weekly_report": "nutrition",
}


def _empty_slots() -> dict[str, Any]:
    return WriteExtract().model_dump()


@dataclass(frozen=True)
class IntentDecision:
    """一次 turn 的理解决策：source 必填，写动作和槽位一并交给下游。"""

    intent: str
    source: str  # boundary / chitchat / llm / default / fallback
    confidence: float | None = None
    reason: str = ""
    write_hint: str = ""
    write_action: str = ""
    slots: dict[str, Any] = field(default_factory=_empty_slots)
    degraded: bool = False
    degraded_detail: str = ""
    understand_failed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_from_previous(intent: str, previous_workflow: str, text: str) -> str:
    """模型误报医疗且没有硬医疗词时，拉回上轮写流程。"""
    if (
        intent == "refuse_or_handoff"
        and previous_workflow in WRITE_FLOWS
        and previous_workflow != "refuse_or_handoff"
        and not is_medical(text)
    ):
        return previous_workflow
    return intent


_PROFILE_CONFIRM_FIELDS = (
    "nickname",
    "gender",
    "age",
    "height_cm",
    "weight_kg",
    "activity_level",
    "goal",
    "allergens_add",
    "allergens_remove",
)
_TASTE_PROFILE_FIELDS = (
    "avoid_foods_add",
    "avoid_foods_remove",
    "preferences_add",
    "preferences_remove",
)


def _defer_taste_patch_to_memory(write_action: str, slots: dict[str, Any]) -> str:
    """口味和普通忌口走长期记忆直接写入，不进档案确认卡。过敏和身体指标仍改档案。"""
    if write_action != "patch_profile":
        return write_action
    if any(slots.get(key) not in (None, "", []) for key in _PROFILE_CONFIRM_FIELDS):
        return write_action
    if any(slots.get(key) for key in _TASTE_PROFILE_FIELDS):
        return ""
    return write_action


def _slots_from_understand(data: Any) -> dict[str, Any]:
    dumped = data.model_dump() if hasattr(data, "model_dump") else dict(data or {})
    slots = _empty_slots()
    for key in slots:
        if key in dumped:
            slots[key] = dumped[key]
    return slots


def _resolve_turn(
    message: str,
    *,
    previous_workflow: str = "",
    draft: dict[str, Any] | None = None,
    history: list[dict[str, Any]] | None = None,
) -> IntentDecision:
    """本轮理解：硬边界 > 寒暄整句 > 一次主模型结构化理解。"""
    text = (message or "").strip()
    if not text:
        return IntentDecision(
            intent="guide", source="default", degraded=True, degraded_detail="empty_message"
        )

    boundary = boundary_intent(text)
    if boundary:
        return IntentDecision(intent=boundary, source="boundary", reason="hard_boundary")
    if is_chitchat(text):
        return IntentDecision(intent="chitchat", source="chitchat", reason="text_chitchat")

    draft_action = str((draft or {}).get("action") or "") if isinstance(draft, dict) else ""
    try:
        result = understand_turn(
            text,
            history=history,
            previous_workflow=previous_workflow,
            draft_action=draft_action,
        )
    except Exception:  # noqa: BLE001
        return IntentDecision(
            intent="chitchat",
            source="fallback",
            reason="understand_failed",
            degraded=True,
            degraded_detail="understand_failed",
            understand_failed=True,
        )

    intent = sanitize_intent(getattr(result, "intent", ""))
    if not intent:
        return IntentDecision(
            intent="chitchat",
            source="fallback",
            reason="understand_failed",
            degraded=True,
            degraded_detail="invalid_intent",
            understand_failed=True,
        )

    intent = _resolve_from_previous(intent, previous_workflow, text)
    write_action = sanitize_write_action(getattr(result, "write_action", "") or getattr(result, "action", ""))
    slots = _slots_from_understand(result)
    write_action = _defer_taste_patch_to_memory(write_action, slots)
    slots["action"] = write_action
    # 草稿专科只在模型给出对应写动作时用于补 intent，不靠查询词表否决。
    if write_action and intent not in WRITE_FLOWS:
        intent = _DRAFT_INTENT.get(write_action, intent)
    return IntentDecision(
        intent=intent,
        source="llm",
        reason=str(getattr(result, "reason", "") or "understand_turn"),
        write_hint=write_action,
        write_action=write_action,
        slots=slots,
    )


def resolve_turn(
    message: str,
    *,
    previous_workflow: str = "",
    draft: dict[str, Any] | None = None,
    history: list[dict[str, Any]] | None = None,
) -> IntentDecision:
    """唯一意图判定入口（含指标采集：次数/来源/耗时/降级，失败静默忽略）。"""
    import time

    started = time.perf_counter()
    decision = _resolve_turn(
        message,
        previous_workflow=previous_workflow,
        draft=draft,
        history=history,
    )
    try:
        from app.agents.observability import metrics

        metrics.record("intent.decisions")
        metrics.record(f"intent.source.{decision.source}")
        if decision.degraded:
            metrics.record("intent.degraded")
        metrics.record_ms("intent.ms", (time.perf_counter() - started) * 1000)
    except Exception:  # noqa: BLE001
        pass
    return decision
