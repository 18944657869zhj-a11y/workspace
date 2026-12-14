"""食材库：从 JSON 加载 + 名称/别名匹配。

后续 `scripts/ingest_kb.py` 会把数据落 MySQL，本模块当前先用 JSON 文件承载纯逻辑。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.domain.models import Category, Ingredient

_DEFAULT_DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "ingredients" / "common_ingredients.json"


class IngredientRepository:
    """内存食材库，支持精确/别名/关键词匹配。"""

    def __init__(self, ingredients: list[Ingredient]):
        self._ingredients: list[Ingredient] = ingredients
        self._by_id: dict[int, Ingredient] = {i.id: i for i in ingredients}

    @classmethod
    def from_json(cls, path: Path | str = _DEFAULT_DATA_PATH) -> "IngredientRepository":
        """从 JSON 文件加载食材库。"""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        ingredients = [Ingredient.model_validate(item) for item in data]
        return cls(ingredients)

    def all(self) -> list[Ingredient]:
        return list(self._ingredients)

    def get_by_id(self, ingredient_id: int) -> Ingredient | None:
        return self._by_id.get(ingredient_id)

    def find_by_name(self, name: str) -> Ingredient | None:
        """名称精确匹配：先匹配标准名，再匹配别名。"""
        normalized = name.strip()
        for ing in self._ingredients:
            if ing.name == normalized:
                return ing
        for ing in self._ingredients:
            if normalized in ing.aliases:
                return ing
        return None

    def search(self, keyword: str, category: Category | None = None) -> list[Ingredient]:
        """关键词模糊匹配（标准名 + 别名子串），可选按分类过滤。"""
        kw = keyword.strip().lower()
        results: list[Ingredient] = []
        for ing in self._ingredients:
            if category is not None and ing.category != category:
                continue
            if kw and not any(kw in name.lower() for name in ing.searchable_names):
                continue
            results.append(ing)
        return results

    def __len__(self) -> int:
        return len(self._ingredients)
