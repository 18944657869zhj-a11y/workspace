"""意图路由：规则优先，未命中再结构化 LLM。"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.ai.assistant.skills.registry import SKILLS
from app.llm.json import invoke_json

Intent = Literal["guide", "fridge_status", "refuse_or_handoff"]


class IntentOut(BaseModel):
    intent: Intent = Field(description="助手技能意图")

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


def llm_route(message: str) -> Intent:
    try:
        data = invoke_json(
            "你是膳识家健康助手的意图分类器。"
            "guide=膳食指南/营养知识；fridge_status=冰箱临期库存；"
            "refuse_or_handoff=求医嘱、诊断、开药等医疗问题。",
            f"用户说：{message}",
            feature="assistant",
            schema=IntentOut,
        )
        intent = str(data.get("intent") or "").strip()
        if intent in SKILLS:
            return intent  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        pass
    return "guide"


def resolve_intent(message: str, forced: str | None = None) -> Intent:
    if forced and forced in SKILLS:
        return forced  # type: ignore[return-value]
    return rule_route(message) or llm_route(message)
