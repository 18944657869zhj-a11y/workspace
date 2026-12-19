"""意图路由：规则优先，未命中再结构化 LLM（对齐保险 intent_router）。"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.llm.json import invoke_json

Intent = Literal["guide", "fridge_status", "refuse_or_handoff"]
INTENTS: frozenset[str] = frozenset(("guide", "fridge_status", "refuse_or_handoff"))


class RouteResult(BaseModel):
    """意图识别结果（含理由，便于观测）。"""

    intent: Intent = Field(description="本轮应进入的专科工作流")
    reason: str = Field(default="", description="判断该意图的理由")


_MEDICAL = re.compile(
    r"(确诊|诊断|处方|开药|用药|癌症|肿瘤|血糖降到|血压药|化疗|手术能不能|治好我)",
)
_FRIDGE = re.compile(
    r"(冰箱|临期|过期|库存|还剩什么|快坏了|清库存)",
)


def rule_route(message: str) -> Intent | None:
    text = message.strip()
    if not text:
        return "guide"
    if _MEDICAL.search(text):
        return "refuse_or_handoff"
    if _FRIDGE.search(text):
        return "fridge_status"
    return None


def llm_route(message: str, previous_workflow: str = "") -> Intent:
    try:
        data = invoke_json(
            "你是膳识家健康助手的意图分类器。"
            "guide=膳食指南/营养知识；fridge_status=冰箱临期库存；"
            "refuse_or_handoff=求医嘱、诊断、开药等医疗问题。"
            "若本轮话术含糊且上轮工作流明确，可延续上轮工作流。",
            f"上轮工作流：{previous_workflow or '无'}\n用户本轮消息：{message}",
            feature="assistant",
            schema=RouteResult,
        )
        intent = str(data.get("intent") or "").strip()
        if intent in INTENTS:
            return intent  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        pass
    return "guide"


def resolve_intent(
    message: str,
    forced: str | None = None,
    previous_workflow: str | None = None,
) -> Intent:
    if forced and forced in INTENTS:
        return forced  # type: ignore[return-value]
    return rule_route(message) or llm_route(message, previous_workflow or "")
