from __future__ import annotations

from typing import Any

from app.ai.assistant.skills.base import SkillContext, SkillReply


class GuideSkill:
    id = "guide"
    description = "膳食指南与食品安全知识问答"

    def run(self, ctx: SkillContext) -> SkillReply:
        ask = (ctx.hooks or {}).get("ask_guide")
        if ask is None:
            return SkillReply(text="知识问答暂时不可用，请稍后再试。", intent=self.id)
        data: dict[str, Any] = ask(ctx.message)
        return SkillReply(
            text=data.get("answer") or "没检索到相关内容",
            sources=data.get("sources") or [],
            intent=self.id,
            meta={"refused": bool(data.get("refused")), "cached": bool(data.get("cached"))},
        )
