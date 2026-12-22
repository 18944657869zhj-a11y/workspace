"""食材只读目录：给助手抽取分类和份重，避免 agents 反向依赖 modules。"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.domain.models import Ingredient

_DATA = Path(__file__).resolve().parents[2] / "data" / "ingredients" / "common_ingredients.json"


@lru_cache
def _items() -> tuple[Ingredient, ...]:
    if not _DATA.is_file():
        return ()
    rows = json.loads(_DATA.read_text(encoding="utf-8"))
    return tuple(Ingredient.model_validate(item) for item in rows)


def find_ingredient(name: str) -> Ingredient | None:
    needle = (name or "").strip()
    if not needle:
        return None
    for item in _items():
        if item.name == needle or needle in item.aliases:
            return item
    return None
