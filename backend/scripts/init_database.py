"""初始化数据库：库不存在则创建，然后建表。

密码只从 .env / 环境变量的 DATABASE_URL 读取，本脚本不出现任何凭证。
用法：.venv\\Scripts\\python.exe scripts\\init_database.py
"""

from __future__ import annotations

import sys

import pymysql
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.infra.db import init_db


def main() -> int:
    url = make_url(get_settings().database_url)
    db_name = url.database or ""
    if not db_name:
        print("DATABASE_URL 缺少数据库名")
        return 1
    # 库名来自本地配置，仍做一次白名单校验，避免拼进 DDL 时出问题
    if not db_name.replace("_", "").isalnum():
        print(f"数据库名非法：{db_name}")
        return 1

    try:
        conn = pymysql.connect(
            host=url.host or "127.0.0.1",
            port=url.port or 3306,
            user=url.username or "root",
            password=url.password or "",
            charset="utf8mb4",
        )
    except pymysql.MySQLError as exc:
        print(f"连接 MySQL 失败：{exc}")
        return 1

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
        print(f"数据库就绪：{db_name}")
    finally:
        conn.close()

    init_db()
    print("表结构就绪")
    return 0


if __name__ == "__main__":
    sys.exit(main())
