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
    """建表（幂等）。

    ponytail: 用 create_all 代替 alembic；表结构稳定、需要可回溯迁移时再引入。
    """
    from app.infra import tables  # noqa: F401 —— 确保模型注册到 Base.metadata

    engine, _ = _ensure_engine()
    Base.metadata.create_all(engine)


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
