"""对话检查点落库：LangGraph 的状态存 MySQL，重启和多进程都能接着聊。

LangGraph 官方只提供内存 / SQLite / PostgreSQL 三种后端，MySQL 走社区的
langgraph-checkpoint-mysql（AIOMySQLSaver）。复用现有 DATABASE_URL 的账号，
checkpoint_* 表由它自己的 setup() 建，不参与我们的 ALTER TABLE 迁移脚本。
"""

from __future__ import annotations

import warnings
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import aiomysql
from langgraph.checkpoint.mysql.aio import AIOMySQLSaver

from app.core.config import get_settings

# 它内部用 JSON_EXTRACT 把 channel_versions 取出来和列比较，这几张表的排序规则必须对齐
_JSON_TABLES = ("checkpoints", "checkpoint_writes", "checkpoint_blobs")


async def _align_json_collation(pool: aiomysql.Pool) -> None:
    """把 checkpoint 表对齐到 JSON 函数返回的排序规则。

    MySQL 8 的 JSON_UNQUOTE 返回 utf8mb4_0900_ai_ci，而库默认是 utf8mb4_unicode_ci，
    两者都是 IMPLICIT 时比较会直接报 1267（Illegal mix of collations）。
    """
    async with pool.acquire() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT COLLATION(JSON_UNQUOTE(JSON_EXTRACT('{\"k\": \"v\"}', '$.k')))"
        )
        row = await cur.fetchone()
        target = row[0] if row else None
        if not target:
            return
        for table in _JSON_TABLES:
            await cur.execute(
                "SELECT table_collation FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table,),
            )
            current = await cur.fetchone()
            # 仅当表排序规则与 JSON 函数返回值不一致时才执行 ALTER，避免每次启动改表
            if current and current[0] != target:
                await cur.execute(
                    f"ALTER TABLE {table} CONVERT TO CHARACTER SET utf8mb4 COLLATE {target}"
                )


@asynccontextmanager
async def checkpointer_lifespan() -> AsyncIterator[AIOMySQLSaver]:
    """启动时建连接池并建表，退出时关闭；调用方把 saver 挂到需要多轮记忆的图上。"""
    # SQLAlchemy 的 DSN 带 +pymysql 驱动前缀，aiomysql 只认纯 mysql://
    dsn = get_settings().database_url.replace("+pymysql", "").replace("+aiomysql", "")
    pool = await aiomysql.create_pool(
        **AIOMySQLSaver.parse_conn_string(dsn),
        charset="utf8mb4",
        autocommit=True,
        minsize=1,
        maxsize=5,
    )
    try:
        saver = AIOMySQLSaver(conn=pool)
        with warnings.catch_warnings():
            # setup() 每次启动都跑一遍建表语句，表已存在时 MySQL 会回 warning，别让它刷屏
            warnings.simplefilter("ignore")
            await saver.setup()
        await _align_json_collation(pool)
        yield saver
    finally:
        pool.close()
        await pool.wait_closed()
