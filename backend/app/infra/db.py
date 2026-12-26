"""数据库连接层：SQLAlchemy 引擎 + 会话。

只负责「连上 MySQL、开会话、建表」，业务表定义在 tables.py。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

# pyrefly: ignore[missing-import]
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings

# 会话提供者：测试可传已有 Session（nullcontext，不自动提交/关闭），
# 生产传 session_scope（每次打开短会话，成功提交、异常回滚、finally 关闭）。
SessionProvider = Session | Callable[[], AbstractContextManager[Session]]


class Base(DeclarativeBase):
    """所有表模型的基类。"""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _ensure_engine() -> tuple[Engine, sessionmaker[Session]]:
    """懒初始化：import 阶段不连库，避免测试/离线场景被数据库拖住。"""
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        # pool_pre_ping 在取连接前探活，避免拿到 MySQL 已断开的空闲连接
        _engine = create_engine(
            settings.database_url,
            pool_pre_ping=True,
            future=True,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout,
            pool_recycle=settings.db_pool_recycle,
        )
        # expire_on_commit=False 让提交后仍能读取已提交对象的属性
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    assert _session_factory is not None
    return _engine, _session_factory


@contextmanager
def open_session(provider: SessionProvider | Any) -> Iterator[Session]:
    """从 Session 或 provider 打开短会话。

    - 传入 Session：直接复用不自动提交/关闭，兼容现有测试与调用方；
    - 传入 provider（如 session_scope）：每次调用新建短会话，按 session_scope 语义提交/回滚/关闭。
    """
    if isinstance(provider, Session):
        yield provider
        return
    if not callable(provider):
        raise TypeError("session provider must be a Session or callable returning context manager")
    with provider() as session:
        yield session


def init_db() -> None:
    """建表（幂等），并清理旧版 user_memories 遗留表（必要时先迁数据再删表）。

    ponytail: 用 create_all 代替 alembic；表结构稳定、需要可回溯迁移时再引入。
    """
    from app.infra import tables  # noqa: F401 —— 确保模型注册到 Base.metadata
    from app.rag.models import KbParentChunk  # noqa: F401 —— 父块表在 rag.models，create_all 前必须导入

    engine, _ = _ensure_engine()
    Base.metadata.create_all(engine)
    _ensure_profile_completed_column(engine)
    _ensure_memory_meta_columns(engine)
    _cleanup_legacy_memories(engine)


def _ensure_profile_completed_column(engine: Engine) -> None:
    """旧库 create_all 不会自动补列：给 user_profiles 补 profile_completed。

    老用户默认补成 1（不打扰已注册用户）；新注册档案由模型默认 0，需完成首次填写。
    """
    try:
        from sqlalchemy import inspect, text

        columns = {col["name"] for col in inspect(engine).get_columns("user_profiles")}
        if "profile_completed" in columns:
            return
        sql = "ALTER TABLE user_profiles ADD COLUMN profile_completed BOOLEAN NOT NULL DEFAULT 1"
        if engine.dialect.name == "mysql":
            sql += " COMMENT '是否已完成首次个人信息填写'"
        with engine.begin() as conn:
            conn.execute(text(sql))
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger("db").warning("user_profiles 补列跳过：%s", exc)


def _ensure_memory_meta_columns(engine: Engine) -> None:
    """旧库 create_all 不会自动补列：给 assistant_memories 补来源和敏感级别。"""
    try:
        from sqlalchemy import inspect, text

        columns = {col["name"] for col in inspect(engine).get_columns("assistant_memories")}
        alters = []
        if "source" not in columns:
            alters.append("ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'explicit'")
        if "sensitivity" not in columns:
            alters.append("ADD COLUMN sensitivity VARCHAR(20) NOT NULL DEFAULT 'preference'")
        if not alters:
            return
        with engine.begin() as conn:
            for clause in alters:
                conn.execute(text(f"ALTER TABLE assistant_memories {clause}"))
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger("db").warning("assistant_memories 补列跳过：%s", exc)


def _cleanup_legacy_memories(engine: Engine) -> None:
    """旧 user_memories 若存在：新表为空时先迁入，然后删除旧表；失败只告警不阻断启动。"""
    try:
        from sqlalchemy import inspect, text

        names = set(inspect(engine).get_table_names())
        if "user_memories" not in names or "assistant_memories" not in names:
            return
        with engine.begin() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM assistant_memories")).scalar() or 0
            if not count:
                # 旧 kind taste/avoid 归入用户偏好通道，其余归入 Agent 笔记通道。
                # 旧行缺审计时间时补当前时间，避免新表 NOT NULL 导致迁移失败。
                conn.execute(
                    text(
                        "INSERT INTO assistant_memories "
                        "(user_id, target, kind, content, source_session_id, status, source, sensitivity, "
                        "is_deleted, deleted_at, created_by, updated_by, created_at, updated_at) "
                        "SELECT user_id, "
                        "CASE WHEN kind IN ('taste', 'avoid') THEN 'user' ELSE 'memory' END, "
                        "COALESCE(kind, 'other'), COALESCE(content, ''), COALESCE(source_session_id, ''), "
                        "COALESCE(status, 'active'), 'explicit', 'preference', COALESCE(is_deleted, 0), deleted_at, "
                        "created_by, updated_by, COALESCE(created_at, CURRENT_TIMESTAMP), "
                        "COALESCE(updated_at, CURRENT_TIMESTAMP) FROM user_memories"
                    )
                )
            # 数据安全迁入（或新表已有数据）后删除旧表，避免遗留双表混淆。
            conn.execute(text("DROP TABLE IF EXISTS user_memories"))
    except Exception as exc:  # noqa: BLE001
        import logging

        logging.getLogger("db").warning("旧长期记忆表清理跳过：%s", exc)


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
