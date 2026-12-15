"""一次性迁移：给已有的餐食、冰箱表补用户归属字段。

旧库由 create_all 建表后，新增模型字段不会自动落到已有表上。
幂等：目标表已有 user_id 就跳过。历史行保留 NULL，新数据按登录用户写入。
用法：.venv\\Scripts\\python.exe scripts\\add_user_columns.py
"""

from __future__ import annotations

import sys

from sqlalchemy import inspect, text

from app.infra.db import _ensure_engine

TABLES = ("meals", "fridge_items")


def main() -> int:
    engine, _ = _ensure_engine()
    inspector = inspect(engine)
    for table in TABLES:
        columns = {col["name"] for col in inspector.get_columns(table)}
        if "user_id" in columns:
            print(f"{table}: 已有 user_id，跳过")
            continue
        with engine.begin() as conn:
            conn.execute(text(f"""
                ALTER TABLE {table}
                    ADD COLUMN user_id INT NULL COMMENT '所属用户ID' AFTER id,
                    ADD INDEX ix_{table}_user_id (user_id),
                    ADD CONSTRAINT fk_{table}_user_id
                        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            """))
        print(f"{table}: 已补 user_id、索引与外键")
    return 0


if __name__ == "__main__":
    sys.exit(main())
