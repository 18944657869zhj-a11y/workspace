"""一次性迁移：给已有表补审计字段、逻辑删除字段与列注释。

幂等：检测到目标表已有 is_deleted 列就跳过，可安全重复执行。
用法：.venv\\Scripts\\python.exe scripts\\add_audit_columns.py
"""

from __future__ import annotations

import sys

from sqlalchemy import inspect, text

from app.infra.db import _ensure_engine

DDL: dict[str, str] = {
    "meals": """
        ALTER TABLE meals
            MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT COMMENT '主键',
            MODIFY COLUMN meal_date DATE NOT NULL COMMENT '用餐日期',
            MODIFY COLUMN meal_type VARCHAR(20) NOT NULL COMMENT '餐次：breakfast早餐/lunch午餐/dinner晚餐/snack其他',
            MODIFY COLUMN source VARCHAR(20) NOT NULL COMMENT '记录来源：recognition拍照识别/manual手动录入',
            MODIFY COLUMN created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
            ADD COLUMN updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                COMMENT '最后更新时间',
            ADD COLUMN created_by BIGINT NULL COMMENT '创建人用户ID，NULL 表示系统写入',
            ADD COLUMN updated_by BIGINT NULL COMMENT '最后更新人用户ID，NULL 表示系统写入',
            ADD COLUMN is_deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '逻辑删除标记：0未删除 1已删除',
            ADD COLUMN deleted_at DATETIME NULL COMMENT '逻辑删除时间，未删除为 NULL',
            ADD INDEX ix_meals_is_deleted (is_deleted),
            COMMENT = '餐食记录表：一行代表一餐'
    """,
    "meal_items": """
        ALTER TABLE meal_items
            MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT COMMENT '主键',
            MODIFY COLUMN meal_id INT NOT NULL COMMENT '所属餐食ID',
            MODIFY COLUMN name VARCHAR(50) NOT NULL COMMENT '食材/菜品名称',
            MODIFY COLUMN category VARCHAR(20) NULL COMMENT '食材分类：谷薯/蔬果/肉蛋/其他',
            MODIFY COLUMN weight_g FLOAT NOT NULL COMMENT '估算可食克重(g)',
            MODIFY COLUMN calories FLOAT NOT NULL COMMENT '热量(kcal)',
            MODIFY COLUMN protein_g FLOAT NOT NULL COMMENT '蛋白质(g)',
            MODIFY COLUMN fat_g FLOAT NOT NULL COMMENT '脂肪(g)',
            MODIFY COLUMN carbs_g FLOAT NOT NULL COMMENT '碳水化合物(g)',
            MODIFY COLUMN fiber_g FLOAT NOT NULL COMMENT '膳食纤维(g)',
            ADD COLUMN created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
            ADD COLUMN updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                COMMENT '最后更新时间',
            ADD COLUMN created_by BIGINT NULL COMMENT '创建人用户ID，NULL 表示系统写入',
            ADD COLUMN updated_by BIGINT NULL COMMENT '最后更新人用户ID，NULL 表示系统写入',
            ADD COLUMN is_deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '逻辑删除标记：0未删除 1已删除',
            ADD COLUMN deleted_at DATETIME NULL COMMENT '逻辑删除时间，未删除为 NULL',
            ADD INDEX ix_meal_items_is_deleted (is_deleted),
            COMMENT = '餐食明细表：一餐下的每个食材及其营养'
    """,
    "fridge_items": """
        ALTER TABLE fridge_items
            MODIFY COLUMN id INT NOT NULL AUTO_INCREMENT COMMENT '主键',
            MODIFY COLUMN name VARCHAR(50) NOT NULL COMMENT '食材名称',
            MODIFY COLUMN quantity VARCHAR(30) NOT NULL COMMENT '数量描述，如「1 份」「500g」',
            MODIFY COLUMN location VARCHAR(10) NOT NULL COMMENT '存放位置：冷藏/冷冻/常温',
            MODIFY COLUMN category VARCHAR(10) NOT NULL COMMENT '食材分类：谷薯/蔬果/肉蛋/豆奶/其他',
            MODIFY COLUMN expiry_date DATE NULL COMMENT '保质期截止日期，NULL 表示未设置',
            MODIFY COLUMN added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '入库时间',
            ADD COLUMN created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
            ADD COLUMN updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
                COMMENT '最后更新时间',
            ADD COLUMN created_by BIGINT NULL COMMENT '创建人用户ID，NULL 表示系统写入',
            ADD COLUMN updated_by BIGINT NULL COMMENT '最后更新人用户ID，NULL 表示系统写入',
            ADD COLUMN is_deleted TINYINT(1) NOT NULL DEFAULT 0 COMMENT '逻辑删除标记：0未删除 1已删除',
            ADD COLUMN deleted_at DATETIME NULL COMMENT '逻辑删除时间，未删除为 NULL',
            ADD INDEX ix_fridge_items_is_deleted (is_deleted),
            COMMENT = '冰箱管家表：用户登记的库存食材'
    """,
}


def main() -> int:
    engine, _ = _ensure_engine()
    inspector = inspect(engine)
    for table, ddl in DDL.items():
        columns = {col["name"] for col in inspector.get_columns(table)}
        if "is_deleted" in columns:
            print(f"{table}: 已有审计字段，跳过")
            continue
        with engine.begin() as conn:
            conn.execute(text(ddl))
        print(f"{table}: 已补注释与审计字段")
    return 0


if __name__ == "__main__":
    sys.exit(main())
