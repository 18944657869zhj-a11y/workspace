"""食材只读目录：给助手抽取分类和份重，避免 agents 反向依赖 modules。

数据来自随包分发的 common_ingredients.json，进程内只加载一次（lru_cache）；
与 modules/ingredient/repository.py 的区别是这里不依赖数据库，专供 agents 层读取。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.domain.models import Ingredient

# 从 domain 目录向上两层到后端根目录，再进 data/ingredients
_DATA = Path(__file__).resolve().parents[2] / "data" / "ingredients" / "common_ingredients.json"


@lru_cache
def _items() -> tuple[Ingredient, ...]:
    # 文件缺失时返回空元组而不是抛错，保证助手在无数据环境下仍可启动
    if not _DATA.is_file():
        return ()
    rows = json.loads(_DATA.read_text(encoding="utf-8"))
    return tuple(Ingredient.model_validate(item) for item in rows)


def find_ingredient(name: str) -> Ingredient | None:
    """按标准名或别名精确查找食材，找不到返回 None。"""
    needle = (name or "").strip()
    if not needle:
        return None
    for item in _items():
        if item.name == needle or needle in item.aliases:
            return item
    return None
