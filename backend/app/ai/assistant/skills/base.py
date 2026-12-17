"""助手技能薄契约：新增能力实现 run 并登记到 registry 即可。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class SkillContext:
    user_id: int
    message: str
    intent: str
    forced_intent: str | None = None
    # modules 注入的可调用能力，避免 ai.skills 反向 import modules
    hooks: dict[str, Any] = field(default_factory=dict)


@dataclass
class SkillReply:
    text: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    intent: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


class Skill(Protocol):
    id: str
    description: str

    def run(self, ctx: SkillContext) -> SkillReply: ...
