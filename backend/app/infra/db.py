"""数据库连接层：SQLAlchemy 引擎 + 会话。

只负责「连上 MySQL、开会话、建表」，业务表定义在 tables.py。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

# pyrefly: ignore[missing-import]
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """所有表模型的基类。"""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _ensure_engine() -> tuple[Engine, sessionmaker[Session]]:
    """懒初始化：import 阶段不连库，避免测试/离线场景被数据库拖住。"""
    global _engine, _session_factory
    if _engine is None:
        # pool_pre_ping 在取连接前探活，避免拿到 MySQL 已断开的空闲连接
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True, future=True)
        # expire_on_commit=False 让提交后仍能读取已提交对象的属性
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    assert _session_factory is not None
    return _engine, _session_factory


def init_db() -> None:
    """建表（幂等），并把旧 user_memories 数据一次性迁入新 assistant_memories 表。

    ponytail: 用 create_all 代替 alembic；表结构稳定、需要可回溯迁移时再引入。
    """
    from app.infra import tables  # noqa: F401 —— 确保模型注册到 Base.metadata

    engine, _ = _ensure_engine()
    Base.metadata.create_all(engine)
    _migrate_legacy_memories(engine)


def _migrate_legacy_memories(engine: Engine) -> None:
    """旧版按 (user_id, kind) 单条记忆 → 新有界双通道条目表；失败只告警，不阻断启动。"""
    try:
        from sqlalchemy import inspect, text

        names = set(inspect(engine).get_table_names())
        if "user_memories" not in names or "assistant_memories" not in names:
            return
        with engine.begin() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM assistant_memories")).scalar() or 0
            if count:
                return
            # 旧 kind taste/avoid 归入用户偏好通道，其余归入 Agent 笔记通道。
            conn.execute(
                text(
                    "INSERT INTO assistant_memories "
                    "(user_id, target, kind, content, source_session_id, status, "
                    "is_deleted, deleted_at, created_by, updated_by, created_at, updated_at) "
                    "SELECT user_id, "
                    "CASE WHEN kind IN ('taste', 'avoid') THEN 'user' ELSE 'memory' END, "
                    "kind, content, source_session_id, status, is_deleted, deleted_at, "
                    "created_by, updated_by, created_at, updated_at FROM user_memories"
                )
            )
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger("db").warning("旧长期记忆迁移跳过：%s", exc)


@contextmanager
def session_scope() -> Iterator[Session]:
    """一次业务操作一个会话，成功提交、异常回滚。"""
    _, factory = _ensure_engine()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
