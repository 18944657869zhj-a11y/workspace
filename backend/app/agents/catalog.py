"""专科目录兼容导出：能力清单已迁至 skills/registry.py。"""

from __future__ import annotations

from app.agents.skills.registry import SKILL_BY_INTENT, SKILLS, SkillSpec, tools_for

SPECIALISTS = SKILLS
SPECIALIST_BY_INTENT = SKILL_BY_INTENT
__all__ = ["SkillSpec", "SKILLS", "SKILL_BY_INTENT", "SPECIALISTS", "SPECIALIST_BY_INTENT", "tools_for"]
