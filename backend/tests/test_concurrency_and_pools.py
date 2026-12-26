"""信号量、httpx、连接池、Outbox CAS/巡检与消费幂等。不依赖真实 RabbitMQ。"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.common.concurrency import AgentConcurrencyLimiter
from app.core.config import get_settings
from app.infra.db import Base, _ensure_engine
from app.infra import tables  # noqa: F401
from app.infra.tables import TaskOutbox
from app.llm.chat import get_async_http_client, get_chat_model, get_http_client, reset_http_clients


def test_semaphore_limits_and_releases(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "agent_max_concurrency", 1)
    monkeypatch.setattr(get_settings(), "agent_acquire_timeout_sec", 0.05)
    limiter = AgentConcurrencyLimiter()

    async def run():
        async with limiter.slot() as first:
            assert first is True
            async with limiter.slot() as second:
                assert second is False
        async with limiter.slot() as third:
            assert third is True

    asyncio.run(run())
    asyncio.run(run())


def test_httpx_singleton_limits_and_reset() -> None:
    reset_http_clients()
    settings = get_settings()
    client = get_http_client()
    async_client = get_async_http_client()
    assert get_http_client() is client
    model = get_chat_model()
    assert model.http_client is client
    pool = getattr(client._transport, "_pool", None)
    if pool is not None:
        assert pool._max_connections == settings.llm_http_max_connections
    timeout = client.timeout
    assert timeout.connect == settings.llm_http_connect_timeout_sec
    assert timeout.read == settings.llm_http_read_timeout_sec
    reset_http_clients()
    assert get_http_client() is not client
    assert get_async_http_client() is not async_client


def test_engine_pool_settings() -> None:
    engine, _ = _ensure_engine()
    settings = get_settings()
    assert engine.pool.size() == settings.db_pool_size
    assert engine.pool._max_overflow == settings.db_max_overflow


@pytest.fixture
def outbox_db(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    @contextmanager
    def scope():
        session = factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setattr("app.infra.outbox.session_scope", scope)
    monkeypatch.setattr("app.infra.task_queue.cache_get", lambda *a, **k: None)
    monkeypatch.setattr("app.infra.task_queue.cache_set", lambda *a, **k: None)
    monkeypatch.setattr("app.infra.task_queue.cache_delete", lambda *a, **k: None)
    monkeypatch.setattr("app.infra.task_queue.set_nx", lambda *a, **k: None)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _add_outbox(session, **kwargs) -> TaskOutbox:
    row = TaskOutbox(
        task_id=kwargs.get("task_id", "t1"),
        routing_key=kwargs.get("routing_key", "task.after_turn"),
        payload_json=kwargs.get("payload_json", "{}"),
        status=kwargs.get("status", "pending"),
        attempts=kwargs.get("attempts", 0),
        sent_at=kwargs.get("sent_at"),
        acked_at=kwargs.get("acked_at"),
        updated_at=kwargs.get("updated_at", datetime.now()),
    )
    session.add(row)
    session.commit()
    return row


def test_outbox_table_indexes(outbox_db) -> None:
    names = {idx["name"] for idx in inspect(outbox_db.get_bind()).get_indexes("task_outbox")}
    assert "ix_task_outbox_status_retry_id" in names


def test_claim_cas_only_one_wins(outbox_db) -> None:
    from app.infra.outbox import claim_pending

    _add_outbox(outbox_db, task_id="claim-1")
    first = claim_pending(outbox_db)
    outbox_db.commit()
    second = claim_pending(outbox_db)
    assert len(first) == 1
    assert second == []


def test_ack_not_overwritten_by_late_sent(outbox_db) -> None:
    from app.infra.outbox import _cas, mark_acked

    _add_outbox(outbox_db, task_id="ack-1", status="sending")
    assert mark_acked("ack-1") is True
    with_session = outbox_db
    assert _cas(with_session, "ack-1", "sending", status="sent") is False
    row = outbox_db.scalar(select(TaskOutbox).where(TaskOutbox.task_id == "ack-1"))
    assert row is not None and row.status == "acked"


def test_publish_failure_backoff_and_failed(outbox_db, monkeypatch) -> None:
    from app.infra import outbox

    _add_outbox(outbox_db, task_id="fail-1")
    monkeypatch.setattr(outbox, "mq_configured", lambda: True)

    async def boom(*a, **k):
        return False

    monkeypatch.setattr(outbox, "publish_task", boom)
    asyncio.run(outbox.relay_once())
    row = outbox_db.scalar(select(TaskOutbox).where(TaskOutbox.task_id == "fail-1"))
    outbox_db.refresh(row)
    assert row.status == "pending"
    assert row.next_retry_at is not None

    row.attempts = get_settings().outbox_max_attempts
    row.status = "pending"
    row.next_retry_at = None
    outbox_db.commit()
    asyncio.run(outbox.relay_once())
    outbox_db.refresh(row)
    assert row.status == "failed"


def test_local_fallback_marks_acked(outbox_db, monkeypatch) -> None:
    from app.infra import outbox
    from app.infra.task_queue import register_task_handler

    seen = {}

    def handler(payload):
        seen["ok"] = True

    register_task_handler("task.after_turn", handler)
    monkeypatch.setattr(outbox, "mq_configured", lambda: False)
    _add_outbox(outbox_db, task_id="local-1", payload_json='{"user_id":1}')
    asyncio.run(outbox.relay_once())
    row = outbox_db.scalar(select(TaskOutbox).where(TaskOutbox.task_id == "local-1"))
    outbox_db.refresh(row)
    assert seen.get("ok") is True
    assert row.status == "acked"


def test_sending_lease_and_unacked_timeout(outbox_db) -> None:
    from app.infra.outbox import recover_leases, recover_unacked

    old = datetime.now() - timedelta(seconds=1000)
    _add_outbox(outbox_db, task_id="lease-1", status="sending", attempts=1, updated_at=old)
    recover_leases(outbox_db)
    outbox_db.commit()
    row = outbox_db.scalar(select(TaskOutbox).where(TaskOutbox.task_id == "lease-1"))
    outbox_db.refresh(row)
    assert row.status == "pending"

    _add_outbox(outbox_db, task_id="ackto-1", status="sent", attempts=1, sent_at=old)
    recover_unacked(outbox_db)
    outbox_db.commit()
    row = outbox_db.scalar(select(TaskOutbox).where(TaskOutbox.task_id == "ackto-1"))
    outbox_db.refresh(row)
    assert row.status == "pending"


def test_manual_retry_and_cleanup(outbox_db) -> None:
    from app.infra.outbox import cleanup, retry_failed

    _add_outbox(outbox_db, task_id="fail-r", status="failed", attempts=9)
    assert retry_failed("fail-r") == 1
    row = outbox_db.scalar(select(TaskOutbox).where(TaskOutbox.task_id == "fail-r"))
    outbox_db.refresh(row)
    assert row.status == "pending" and row.attempts == 0

    old = datetime.now() - timedelta(days=40)
    acked = _add_outbox(outbox_db, task_id="old-ack", status="acked", acked_at=old)
    pending = _add_outbox(outbox_db, task_id="keep-p", status="pending")
    cleanup(outbox_db)
    outbox_db.commit()
    outbox_db.refresh(acked)
    outbox_db.refresh(pending)
    assert acked.is_deleted is True
    assert pending.is_deleted is False


def test_handle_envelope_done_and_lock(monkeypatch) -> None:
    from app.infra import task_queue

    store: dict[str, object] = {}

    monkeypatch.setattr(task_queue, "cache_get", lambda key: store.get(key))
    monkeypatch.setattr(task_queue, "cache_set", lambda key, value, ttl_sec=0: store.__setitem__(key, value))
    monkeypatch.setattr(task_queue, "cache_delete", lambda key: store.pop(key, None))

    def set_nx(key, value, ttl):
        if key in store:
            return False
        store[key] = value
        return True

    monkeypatch.setattr(task_queue, "set_nx", set_nx)
    monkeypatch.setattr("app.infra.outbox.mark_acked", lambda task_id: True)

    ran = {"n": 0}

    def handler(payload):
        ran["n"] += 1

    task_queue.register_task_handler("task.after_turn", handler)
    envelope = {"task_id": "idemp-1", "routing_key": "task.after_turn", "retry": 0, "payload": {"session_id": "s"}}
    assert asyncio.run(task_queue.handle_envelope(envelope)) == "ack"
    store["mq:done:idemp-1"] = True
    assert asyncio.run(task_queue.handle_envelope(envelope)) == "ack"
    assert ran["n"] == 1

    store["mq:lock:idemp-2"] = "1"
    envelope2 = {"task_id": "idemp-2", "routing_key": "task.after_turn", "retry": 0, "payload": {}}
    assert asyncio.run(task_queue.handle_envelope(envelope2)) == "retry"


def test_session_serial_lock(monkeypatch) -> None:
    from app.infra import task_queue

    held = {"asst:after_turn:lock:same": "1"}
    monkeypatch.setattr(task_queue, "cache_get", lambda key: None)
    monkeypatch.setattr(task_queue, "set_nx", lambda key, value, ttl: False if key in held else True)
    monkeypatch.setattr(task_queue, "cache_delete", lambda key: None)
    monkeypatch.setattr(task_queue, "cache_set", lambda *a, **k: None)
    task_queue.register_task_handler("task.after_turn", lambda payload: None)
    envelope = {
        "task_id": "sess-1",
        "routing_key": "task.after_turn",
        "retry": 0,
        "payload": {"session_id": "same"},
    }
    assert asyncio.run(task_queue.handle_envelope(envelope)) == "retry"


def test_publish_returns_false_when_unconfigured(monkeypatch) -> None:
    from app.infra.task_queue import publish_task

    monkeypatch.setattr(get_settings(), "rabbitmq_url", "")
    assert asyncio.run(publish_task("task.after_turn", {}, "x")) is False
