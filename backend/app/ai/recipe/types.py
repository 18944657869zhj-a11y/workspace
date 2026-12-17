"""菜谱 AI 入参：纯数据，由 modules 组装后传入。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RecipeContext:
    fridge_text: str = ""
    recent_names: list[str] = field(default_factory=list)
    favorite_names: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    guide: str = ""
