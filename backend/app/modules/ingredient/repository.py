"""食材库：数据源可切换（MySQL / JSON），提供名称、别名、关键词匹配。

食材库是只读参考数据、量级小（<1 万条），启动时全量载入内存，
比每次识别都查库快得多；DB 的价值在于存储、维护与扩展。
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from app.domain.models import Category, Ingredient, NutritionFacts

# 数据库不可用或表为空时的兜底食材库路径（相对本文件向上三层到后端根目录）
_DEFAULT_DATA_PATH = Path(__file__).resolve().parents[3] / "data" / "ingredients" / "common_ingredients.json"


class IngredientRepository:
    """内存食材库，支持精确/别名/关键词匹配。"""

    def __init__(self, ingredients: list[Ingredient]):
        self._ingredients: list[Ingredient] = ingredients
        # 按 id 建索引，供按主键 O(1) 查找
        self._by_id: dict[int, Ingredient] = {i.id: i for i in ingredients}

    @classmethod
    def from_json(cls, path: Path | str = _DEFAULT_DATA_PATH) -> "IngredientRepository":
        """从 JSON 文件加载食材库。"""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        ingredients = [Ingredient.model_validate(item) for item in data]
        return cls(ingredients)

    @classmethod
    def from_db(cls) -> "IngredientRepository":
        """从 MySQL 加载食材库；表为空或数据库不可用时回落 JSON，保证服务可用。"""
        from app.infra.db import session_scope
        from app.infra.tables import Ingredient as IngredientRow

        try:
            with session_scope() as session:
                rows = session.scalars(
                    select(IngredientRow).where(IngredientRow.is_deleted.is_(False))
                ).all()
            if rows:
                return cls([
                    Ingredient(
                        id=row.id,
                        name=row.name,
                        aliases=json.loads(row.aliases or "[]"),
                        category=Category(row.category),
                        per_100g=NutritionFacts(
                            calories=row.calories,
                            protein_g=row.protein_g,
                            fat_g=row.fat_g,
                            carbs_g=row.carbs_g,
                            fiber_g=row.fiber_g,
                        ),
                        unit_weight_g=row.unit_weight_g,
                    )
                    for row in rows
                ])
        except Exception:  # noqa: BLE001
            pass  # 数据库异常不能阻断识别
        return cls.from_json()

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


_default_repo: IngredientRepository | None = None


def get_default_repo() -> IngredientRepository:
    """进程内单例：首次访问时从 DB 加载，之后复用，避免每次识别都读库。"""
    global _default_repo
    if _default_repo is None:
        _default_repo = IngredientRepository.from_db()
    return _default_repo
