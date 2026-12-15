"""把 common_ingredients.json 导入 MySQL 的 ingredients 表（幂等，按 name upsert）。

用法（在 backend 目录下）：
    python scripts/import_ingredients.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.infra.db import init_db, session_scope  # noqa: E402
from app.infra.tables import Ingredient as IngredientRow  # noqa: E402

_DATA = Path(__file__).resolve().parents[1] / "data" / "ingredients" / "common_ingredients.json"


def main() -> None:
    init_db()  # 确保表存在
    items = json.loads(_DATA.read_text(encoding="utf-8"))

    inserted = updated = 0
    with session_scope() as session:
        existing = {r.name: r for r in session.scalars(select(IngredientRow)).all()}
        for item in items:
            per = item["per_100g"]
            values = {
                "aliases": json.dumps(item.get("aliases", []), ensure_ascii=False),
                "category": item["category"],
                "calories": per["calories"],
                "protein_g": per["protein_g"],
                "fat_g": per["fat_g"],
                "carbs_g": per["carbs_g"],
                "fiber_g": per["fiber_g"],
                "unit_weight_g": item.get("unit_weight_g", 100),
            }
            row = existing.get(item["name"])
            if row is None:
                session.add(IngredientRow(name=item["name"], **values))
                inserted += 1
            else:
                for key, value in values.items():
                    setattr(row, key, value)
                updated += 1

    print(f"导入完成：新增 {inserted} 条，更新 {updated} 条，源数据共 {len(items)} 条")


if __name__ == "__main__":
    main()
