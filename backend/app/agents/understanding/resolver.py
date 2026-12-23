"""意图判定总入口 resolve_turn：边界 → 黏性 → BERT → qwen → 主模型兜底。

全仓对需求意图的唯一判定入口；结果带 source/confidence/degraded 写入账本，下游只读不重算。
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from app.agents.understanding.intent_bert import MIN_CONFIDENCE, _bundle, predict_intent
from app.agents.memory import is_chitchat
from app.agents.understanding import classify as classifier
from app.agents.understanding.boundary import boundary_intent, is_medical
from app.agents.understanding.classify import INTENTS
from app.agents.writes.policy import (
    fridge_delete_followup,
    is_ack_confirmation,
    is_query_turn,
    is_write_turn,
)
from app.agents.writes.contract import WRITE_FLOWS, WRITE_TOOLS

# 模型给出的 write_hint 只接受白名单动作名（含只读预览 preview_meal_plan），其余清空。
_WRITE_HINTS = frozenset(WRITE_TOOLS) | {"preview_meal_plan"}


def _sanitize_write_hint(raw: Any) -> str:
    value = str(raw or "").strip()
    # 模型按提示词填 write（写轮标记）；也兼容直接给动作名，非法值一律清空。
    if value.lower() == "write":
        return "write"
    return value if value in _WRITE_HINTS else ""

# 写后质疑句必须回到原专科，避免“没变啊”这类跟进句被判成营养或闲聊（确定性黏性，不是路由优先级）。
_CONTRADICTION = re.compile(
    r"(没变|没改|没更新|没生效|没成功|没有变|没有改|没删|没加|没有删|没有加|不对|错了|怎么没)"
)

# 未完成写草稿的动作 → 所属专科；用于草稿黏性，不用于常规路由。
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

# 写草稿只在模型判成这些非写意图时才纠偏回草稿专科（明确查询或明确写动作不纠偏）。
_DRAFT_PULLBACK = frozenset({"guide", "chitchat", "refuse_or_handoff"})
# 营养类专属词：文本明确在问营养/热量/摄入时，才保留 nutrition，不被记餐草稿拉回。
_NUTRITION_QUERY = re.compile(r"(热量|营养|周报|四季周记|季周记|趋势|汇总|摄入|达成率|蛋白|脂肪|碳水|千卡|kcal|营养素)")
# BERT 高置信短路阈值：达到该阈值且预测类别稳定时，不再调用 qwen1.5b 参与分类。
BERT_SHORTCUT_CONFIDENCE = 0.9
# 黄金集实测这三类在高置信下仍会误判（profile→guide、meals→nutrition/meal_plan），保留 qwen+仲裁复核。
_BERT_SHORTCUT_SKIP_INTENTS = frozenset({"guide", "meal_plan", "nutrition"})


@dataclass(frozen=True)
class IntentDecision:
    """一次 turn 的意图决策：source 必填，所有兜底路径带 degraded 标记。"""

    intent: str
    source: str  # boundary / chitchat / sticky / bert / qwen / llm / forced / default / fallback
    confidence: float | None = None
    reason: str = ""
    needs_rewrite: bool = False
    write_hint: str = ""
    degraded: bool = False
    degraded_detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_from_previous(intent: str, previous_workflow: str, text: str) -> str:
    """合并原三处“模型误报医疗→拉回上轮写流程”的后处理，只在非硬医疗词时生效。"""
    if (
        intent == "refuse_or_handoff"
        and previous_workflow in WRITE_FLOWS
        and previous_workflow != "refuse_or_handoff"
        and not is_medical(text)
    ):
        return previous_workflow
    return intent


def _resolve_turn(
    message: str,
    *,
    previous_workflow: str = "",
    draft: dict[str, Any] | None = None,
) -> IntentDecision:
    """本轮意图：硬边界 > 黏性 > BERT > qwen 分类 > 主模型兜底。"""
    text = (message or "").strip()
    if not text:
        return IntentDecision(
            intent="guide", source="default", degraded=True, degraded_detail="empty_message"
        )

    # 1) 硬边界：医疗拒答、配料表引导先于模型，任何模型判定都不得覆盖。
    boundary = boundary_intent(text)
    if boundary:
        return IntentDecision(intent=boundary, source="boundary", reason="hard_boundary")
    # 寒暄是纯文本性质，不依赖领域理解，保留确定性通道（is_chitchat 仅做整句匹配）。
    if is_chitchat(text):
        return IntentDecision(intent="chitchat", source="chitchat", reason="text_chitchat")

    # 2) 确定性黏性：确认句/质疑句粘住上轮写流程；冰箱删除草稿的跟进句粘住删除流程。
    if previous_workflow in WRITE_FLOWS and (
        is_ack_confirmation(text) or _CONTRADICTION.search(text)
    ):
        return IntentDecision(intent=previous_workflow, source="sticky", reason="follow_up")
    draft_action = str((draft or {}).get("action") or "") if isinstance(draft, dict) else ""
    if draft_action == "delete_fridge_item" and (
        fridge_delete_followup(text) or is_write_turn("fridge_status", text)
    ):
        return IntentDecision(
            intent="fridge_status",
            source="sticky",
            reason="draft_delete_followup",
            write_hint="delete_fridge_item",
        )

    degraded = False
    degraded_detail: list[str] = []

    # 3) 本地 BERT 先验：只作候选证据，不单独覆盖语义分类；与 qwen 一致才直接采信。
    bert_pred: tuple[str, float] | None = None
    if _bundle() is None:
        degraded = True
        degraded_detail.append("bert_unavailable")
    else:
        pred = predict_intent(text)
        if (
            pred
            and pred.get("intent") in INTENTS
            and float(pred.get("confidence") or 0) >= MIN_CONFIDENCE
        ):
            bert_pred = (str(pred["intent"]), float(pred.get("confidence") or 0))

    # 4) BERT 高置信短路：≥0.9 且预测类别稳定时直接采信，不再调用 qwen1.5b 分类；
    #    命中跳过集合（guide/meal_plan/nutrition）时仍走 qwen 共识/仲裁复核。
    confidence: float | None = None
    bert_shortcut = bool(
        bert_pred
        and bert_pred[1] >= BERT_SHORTCUT_CONFIDENCE
        and bert_pred[0] not in _BERT_SHORTCUT_SKIP_INTENTS
    )
    if bert_shortcut and bert_pred is not None:
        intent, source, reason = bert_pred[0], "bert", "bert_high_confidence_skip_qwen"
        confidence = bert_pred[1]
    else:
        # qwen1.5b 结构化分类（feature=assistant → get_fast_chat_model）；失败先看 BERT 先验，再回落主模型。
        try:
            result = classifier.classify(
                text, previous_workflow=previous_workflow, draft_action=draft_action, fast=True
            )
            intent, source, reason = str(result.intent), "qwen", str(result.reason or "")
        except Exception:  # noqa: BLE001
            degraded = True
            degraded_detail.append("qwen_failed")
            if bert_pred is not None:
                intent, source, reason = bert_pred[0], "bert", "bert_prior_qwen_failed"
                confidence = bert_pred[1]
            else:
                try:
                    result = classifier.classify(
                        text, previous_workflow=previous_workflow, draft_action=draft_action, fast=False
                    )
                    intent, source, reason = str(result.intent), "llm", str(result.reason or "")
                except Exception:  # noqa: BLE001
                    degraded_detail.append("llm_failed")
                    return IntentDecision(
                        intent="chitchat",
                        source="fallback",
                        reason="model_unavailable_fallback_chitchat",
                        degraded=True,
                        degraded_detail=";".join(degraded_detail),
                    )

        if intent not in INTENTS:
            # 模型绕过了类型约束也不允许未知节点名进入路由；降级到固定兜底。
            return IntentDecision(
                intent="chitchat",
                source="fallback",
                reason="invalid_intent_fallback",
                degraded=True,
                degraded_detail=";".join([*degraded_detail, "invalid_intent"]),
            )

        # 4b) BERT 与 qwen 一致性校验：一致采信为共识；不一致由主模型仲裁，仲裁失败保留 qwen。
        if bert_pred is not None and source == "qwen":
            bert_intent, bert_conf = bert_pred
            if bert_intent == intent:
                source, reason, confidence = "bert", "consensus_bert_qwen", bert_conf
            else:
                qwen_intent = intent
                try:
                    arbiter = classifier.classify(
                        text, previous_workflow=previous_workflow, draft_action=draft_action, fast=False
                    )
                    arbiter_intent = str(arbiter.intent)
                    if arbiter_intent in INTENTS:
                        intent, source, confidence = arbiter_intent, "llm", None
                        reason = f"arbitrate dispute bert={bert_intent} qwen={qwen_intent}"
                    else:
                        degraded = True
                        degraded_detail.append("arbiter_invalid")
                except Exception:  # noqa: BLE001
                    degraded = True
                    degraded_detail.append("arbiter_failed")

    intent = _resolve_from_previous(intent, previous_workflow, text)

    # 5) 写轮提示：仅写流程意图才追加一次小模型调用；BERT 短路轮不再调 qwen1.5b，
    #    由 is_write_turn 规则兜底缓冲判定；其余情况失败也静默回退。
    write_hint = ""
    if intent in WRITE_FLOWS and not bert_shortcut:
        try:
            write_hint = _sanitize_write_hint(classifier.classify_write_hint(text, intent=intent))
        except Exception:  # noqa: BLE001
            write_hint = ""

    # 6) 草稿黏性（模型已判完之后）：未完成写草稿+非查询句+模型判成非写意图时拉回草稿专科。
    draft_intent = _DRAFT_INTENT.get(draft_action, "")
    # 模型把追问克重/续答误判成 nutrition 时也拉回草稿专科；但文本明确问营养/热量/周报时保留 nutrition。
    pullable = intent in _DRAFT_PULLBACK or (
        intent == "nutrition" and not _NUTRITION_QUERY.search(text)
    )
    if draft_intent and not is_query_turn(text) and pullable:
        return IntentDecision(
            intent=draft_intent,
            source="sticky",
            reason=f"draft_pullback:{draft_action}",
            write_hint=draft_action if draft_action in _WRITE_HINTS else "",
            degraded=degraded,
            degraded_detail=";".join(degraded_detail),
        )

    return IntentDecision(
        intent=intent,
        source=source,
        reason=reason,
        confidence=confidence,
        write_hint=write_hint,
        degraded=degraded,
        degraded_detail=";".join(degraded_detail),
    )


def resolve_turn(
    message: str,
    *,
    previous_workflow: str = "",
    draft: dict[str, Any] | None = None,
) -> IntentDecision:
    """唯一意图判定入口（含指标采集：次数/来源/耗时/降级，失败静默忽略）。"""
    import time

    started = time.perf_counter()
    decision = _resolve_turn(message, previous_workflow=previous_workflow, draft=draft)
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



def resolve_intent(
    message: str,
    previous_workflow: str | None = None,
) -> str:
    """兼容接口：只返回意图字符串；完整决策请用 resolve_turn。"""
    return resolve_turn(
        message,
        previous_workflow=previous_workflow or "",
    ).intent
