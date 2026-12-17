from __future__ import annotations

from app.ai.assistant.skills.fridge_status import FridgeStatusSkill
from app.ai.assistant.skills.guide import GuideSkill
from app.ai.assistant.skills.refuse import RefuseSkill

SKILLS = {
    GuideSkill.id: GuideSkill(),
    FridgeStatusSkill.id: FridgeStatusSkill(),
    RefuseSkill.id: RefuseSkill(),
}


def get_skill(intent: str):
    return SKILLS.get(intent) or SKILLS[GuideSkill.id]
