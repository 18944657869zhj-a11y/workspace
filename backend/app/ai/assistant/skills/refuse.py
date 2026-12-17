from __future__ import annotations

from app.ai.assistant.skills.base import SkillContext, SkillReply

_REFUSE_TEXT = (
    "这个问题更偏医疗诊断或处方建议，我没法替代医生或临床营养师。"
    "日常吃喝可以继续问我；涉及疾病治疗、用药、检验解读，请咨询正规医疗机构。"
)


class RefuseSkill:
    id = "refuse_or_handoff"
    description = "拒答医疗诊断与处方类问题"

    def run(self, ctx: SkillContext) -> SkillReply:
        return SkillReply(text=_REFUSE_TEXT, intent=self.id)
