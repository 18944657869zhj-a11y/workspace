"""给旧冰箱表补库存物品字段，并允许保质期为空；可重复执行。

用法：在 backend 目录执行 .venv\\Scripts\\python.exe -m scripts.upgrade_fridge_inventory
"""

from __future__ import annotations

import sys

from sqlalchemy import inspect, text

from app.infra.db import _ensure_engine


COLUMNS = {
    "item_type": "VARCHAR(20) NOT NULL DEFAULT 'ingredient' COMMENT '物品类型：ingredient食材/leftover剩菜熟食'",
    "alias": "VARCHAR(50) NULL COMMENT '别名'",
    "note": "VARCHAR(200) NULL COMMENT '备注'",
    "production_date": "DATE NULL COMMENT '生产日期或放入冰箱日期'",
    "shelf_life_days": "INT NULL COMMENT '保质天数或建议食用天数'",
}


def main() -> int:
    engine, _ = _ensure_engine()
    existing = {col["name"] for col in inspect(engine).get_columns("fridge_items")}
    with engine.begin() as conn:
        for name, definition in COLUMNS.items():
            if name not in existing:
                conn.execute(text(f"ALTER TABLE fridge_items ADD COLUMN {name} {definition}"))
                print(f"fridge_items: 已补 {name}")
        conn.execute(text(
            "ALTER TABLE fridge_items "
            "MODIFY COLUMN expiry_date DATE NULL COMMENT '保质期截止日期，NULL 表示未设置'"
        ))
        conn.execute(text("UPDATE fridge_items SET category = '蔬果' WHERE category IN ('蔬菜', '水果')"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
