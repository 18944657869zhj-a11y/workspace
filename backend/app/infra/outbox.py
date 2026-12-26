"""Outbox 写入、CAS 状态迁移、Relay 巡检/重发/清理与人工重试。"""

from __future__ import annotations

import asyncio
import json
import random
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.infra.db import session_scope
from app.infra.tables import TaskOutbox
from app.infra.task_queue import (
    TASK_AFTER_TURN,
    mq_configured,
    publish_task,
    register_task_handler,
)

logger = get_logger("outbox")

_relay_task: asyncio.Task[None] | None = None
_relay_stop: asyncio.Event | None = None
_relay_wake: asyncio.Event | None = None
_local_sem: asyncio.Semaphore | None = None


def _now() -> datetime:
    return datetime.now()


def enqueue_task(
    session: Session,
    *,
    routing_key: str,
    payload: dict[str, Any],
    task_id: str | None = None,
) -> str:
    tid = task_id or str(uuid4())
    session.add(
        TaskOutbox(
            task_id=tid,
            exchange_name=get_settings().mq_exchange_name,
            routing_key=routing_key,
            payload_json=json.dumps(payload, ensure_ascii=False),
            status="pending",
        )
    )
    session.flush()
    return tid


def enqueue_after_turn(
    session: Session,
    *,
    user_id: int,
    session_id: str,
    message: str,
    answer: str,
    intent: str = "",
) -> str:
    return enqueue_task(
        session,
        routing_key=TASK_AFTER_TURN,
        payload={
            "user_id": user_id,
            "session_id": session_id,
            "message": message,
            "answer": answer,
            "intent": intent,
        },
    )


def _cas(
    session: Session,
    task_id: str,
    expected: str,
    **values: Any,
) -> bool:
    values["updated_at"] = _now()
    result = session.execute(
        update(TaskOutbox)
        .where(
            TaskOutbox.task_id == task_id,
            TaskOutbox.status == expected,
            TaskOutbox.is_deleted.is_(False),
        )
        .values(**values)
    )
    return int(result.rowcount or 0) == 1


def mark_acked(task_id: str) -> bool:
    with session_scope() as session:
        # worker 可能快过 Relay 回写 sent，sending 也允许签收，避免随后被标 sent 后再超时重发
        if _cas(session, task_id, "sent", status="acked", acked_at=_now()):
            return True
        return _cas(session, task_id, "sending", status="acked", acked_at=_now(), sent_at=_now())


def mark_failed_from_dlq(task_id: str, error: str) -> bool:
    with session_scope() as session:
        return _cas(
            session,
            task_id,
            "sent",
            status="failed",
            last_error=(error or "")[:500],
        )


def retry_failed(task_id: str | None = None) -> int:
    with session_scope() as session:
        stmt = (
            update(TaskOutbox)
            .where(TaskOutbox.status == "failed", TaskOutbox.is_deleted.is_(False))
            .values(
                status="pending",
                attempts=0,
                next_retry_at=None,
                last_error="",
                sent_at=None,
                acked_at=None,
                updated_at=_now(),
            )
        )
        if task_id:
            stmt = stmt.where(TaskOutbox.task_id == task_id)
        result = session.execute(stmt)
        return int(result.rowcount or 0)


def list_failed(offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.scalars(
            select(TaskOutbox)
            .where(TaskOutbox.status == "failed", TaskOutbox.is_deleted.is_(False))
            .order_by(TaskOutbox.id)
            .offset(offset)
            .limit(limit)
        ).all()
        return [
            {
                "task_id": row.task_id,
                "routing_key": row.routing_key,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "updated_at": row.updated_at.isoformat() if row.updated_at else "",
            }
            for row in rows
        ]


def _backoff(attempts: int) -> datetime:
    base = get_settings().outbox_retry_base_sec
    delay = base * (2 ** max(attempts - 1, 0))
    jitter = random.uniform(0, base)
    return _now() + timedelta(seconds=delay + jitter)


def recover_leases(session: Session) -> int:
    settings = get_settings()
    cutoff = _now() - timedelta(seconds=settings.outbox_lease_sec)
    rows = session.scalars(
        select(TaskOutbox).where(
            TaskOutbox.status == "sending",
            TaskOutbox.updated_at < cutoff,
            TaskOutbox.is_deleted.is_(False),
        )
    ).all()
    changed = 0
    for row in rows:
        if row.attempts >= settings.outbox_max_attempts:
            ok = _cas(session, row.task_id, "sending", status="failed", last_error="sending 租约超时")
        else:
            ok = _cas(
                session,
                row.task_id,
                "sending",
                status="pending",
                next_retry_at=_now(),
                last_error="sending 租约超时，重新投递",
            )
        changed += int(ok)
    return changed


def recover_unacked(session: Session) -> int:
    settings = get_settings()
    cutoff = _now() - timedelta(seconds=settings.outbox_ack_timeout_sec)
    rows = session.scalars(
        select(TaskOutbox).where(
            TaskOutbox.status == "sent",
            TaskOutbox.acked_at.is_(None),
            TaskOutbox.sent_at.is_not(None),
            TaskOutbox.sent_at < cutoff,
            TaskOutbox.is_deleted.is_(False),
        )
    ).all()
    changed = 0
    for row in rows:
        if row.attempts >= settings.outbox_max_attempts:
            ok = session.execute(
                update(TaskOutbox)
                .where(
                    TaskOutbox.task_id == row.task_id,
                    TaskOutbox.status == "sent",
                    TaskOutbox.acked_at.is_(None),
                )
                .values(status="failed", last_error="签收超时且超过重试上限", updated_at=_now())
            )
            changed += int(ok.rowcount or 0) == 1
        else:
            ok = session.execute(
                update(TaskOutbox)
                .where(
                    TaskOutbox.task_id == row.task_id,
                    TaskOutbox.status == "sent",
                    TaskOutbox.acked_at.is_(None),
                    TaskOutbox.sent_at < cutoff,
                )
                .values(
                    status="pending",
                    next_retry_at=_now(),
                    last_error="签收超时，重新投递",
                    updated_at=_now(),
                )
            )
            changed += int(int(ok.rowcount or 0) == 1)
    return changed


def claim_pending(session: Session) -> list[TaskOutbox]:
    settings = get_settings()
    now = _now()
    stmt = (
        select(TaskOutbox)
        .where(
            TaskOutbox.status == "pending",
            TaskOutbox.is_deleted.is_(False),
            (TaskOutbox.next_retry_at.is_(None)) | (TaskOutbox.next_retry_at <= now),
        )
        .order_by(TaskOutbox.id)
        .limit(settings.outbox_batch_size)
    )
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "mysql":
        stmt = stmt.with_for_update(skip_locked=True)
    rows = list(session.scalars(stmt).all())
    claimed: list[TaskOutbox] = []
    for row in rows:
        if _cas(
            session,
            row.task_id,
            "pending",
            status="sending",
            attempts=row.attempts + 1,
            next_retry_at=None,
        ):
            session.refresh(row)
            claimed.append(row)
    return claimed


def cleanup(session: Session) -> int:
    settings = get_settings()
    acked_before = _now() - timedelta(days=settings.outbox_retention_days)
    failed_before = _now() - timedelta(days=settings.outbox_failed_retention_days)
    n = 0
    for status, cutoff, field in (
        ("acked", acked_before, TaskOutbox.acked_at),
        ("failed", failed_before, TaskOutbox.updated_at),
    ):
        rows = session.scalars(
            select(TaskOutbox).where(
                TaskOutbox.status == status,
                TaskOutbox.is_deleted.is_(False),
                field.is_not(None),
                field < cutoff,
            )
        ).all()
        for row in rows:
            row.is_deleted = True
            row.deleted_at = _now()
            row.updated_at = _now()
            n += 1
    return n


async def _dispatch(row: TaskOutbox) -> tuple[bool, str, bool]:
    """返回 (成功, 错误, 是否本地降级完成)。"""
    payload = json.loads(row.payload_json or "{}")
    if mq_configured():
        ok = await publish_task(row.routing_key, payload, row.task_id)
        return ok, "" if ok else "publish 失败", False
    handler_ok = await _run_local(row.routing_key, payload)
    return handler_ok, "" if handler_ok else "本地降级执行失败", True


async def _run_local(routing_key: str, payload: dict[str, Any]) -> bool:
    global _local_sem
    from app.infra.task_queue import _handlers

    handler = _handlers.get(routing_key)
    if handler is None:
        return False
    if _local_sem is None:
        _local_sem = asyncio.Semaphore(get_settings().mq_worker_concurrency)
    async with _local_sem:
        try:
            result = handler(payload)
            if asyncio.iscoroutine(result):
                await result
            return True
        except Exception as exc:  # noqa: BLE001
            logger.exception("本地降级执行失败：%s", exc)
            return False


def _write_result(task_id: str, ok: bool, error: str, local_done: bool, attempts: int) -> None:
    settings = get_settings()
    with session_scope() as session:
        if ok and local_done:
            _cas(session, task_id, "sending", status="acked", sent_at=_now(), acked_at=_now(), last_error="")
            return
        if ok:
            # worker 可能已快速写成 acked，CAS 失败则不覆盖
            _cas(session, task_id, "sending", status="sent", sent_at=_now(), last_error="")
            return
        if attempts >= settings.outbox_max_attempts:
            _cas(session, task_id, "sending", status="failed", last_error=(error or "投递失败")[:500])
            logger.warning("Outbox 任务失败 task_id=%s attempts=%s err=%s", task_id, attempts, error)
            return
        _cas(
            session,
            task_id,
            "sending",
            status="pending",
            last_error=(error or "投递失败")[:500],
            next_retry_at=_backoff(attempts),
        )


async def relay_once() -> dict[str, int]:
    stats = {"lease": 0, "unacked": 0, "claimed": 0, "ok": 0, "fail": 0, "cleaned": 0}
    with session_scope() as session:
        stats["lease"] = recover_leases(session)
        stats["unacked"] = recover_unacked(session)
        claimed = claim_pending(session)
        snapshots = [
            {
                "task_id": row.task_id,
                "routing_key": row.routing_key,
                "payload_json": row.payload_json,
                "attempts": row.attempts,
            }
            for row in claimed
        ]
        stats["claimed"] = len(snapshots)
    for item in snapshots:
        row = TaskOutbox(
            task_id=item["task_id"],
            routing_key=item["routing_key"],
            payload_json=item["payload_json"],
            attempts=item["attempts"],
        )
        ok, error, local_done = await _dispatch(row)
        _write_result(item["task_id"], ok, error, local_done, item["attempts"])
        stats["ok" if ok else "fail"] += 1
    with session_scope() as session:
        stats["cleaned"] = cleanup(session)
    if any(stats.values()):
        logger.info("Outbox 巡检 %s", stats)
    return stats


async def _relay_loop() -> None:
    assert _relay_stop is not None and _relay_wake is not None
    interval = get_settings().outbox_poll_interval_sec
    while not _relay_stop.is_set():
        try:
            await relay_once()
        except Exception:  # noqa: BLE001
            logger.exception("OutboxRelay 本轮失败")
        _relay_wake.clear()
        try:
            await asyncio.wait_for(_relay_wake.wait(), timeout=interval)
        except TimeoutError:
            pass
        if _relay_stop.is_set():
            break


def wake_relay() -> None:
    if _relay_wake is not None:
        _relay_wake.set()
        return
    # shortcut: lifespan 未启动 Relay 时回退进程内 after_turn，测试夹具不必拉起后台循环


def relay_running() -> bool:
    return _relay_task is not None and not _relay_task.done()


def _after_turn_handler(payload: dict[str, Any]) -> None:
    from app.modules.assistant.service import run_after_turn

    run_after_turn(
        int(payload["user_id"]),
        str(payload["session_id"]),
        str(payload.get("message") or ""),
        str(payload.get("answer") or ""),
        str(payload.get("intent") or ""),
        raise_errors=True,
    )


async def start_relay() -> None:
    global _relay_task, _relay_stop, _relay_wake, _local_sem
    register_task_handler(TASK_AFTER_TURN, _after_turn_handler)
    _relay_stop = asyncio.Event()
    _relay_wake = asyncio.Event()
    _local_sem = asyncio.Semaphore(get_settings().mq_worker_concurrency)
    _relay_task = asyncio.create_task(_relay_loop())


async def stop_relay() -> None:
    global _relay_task
    if _relay_stop is not None:
        _relay_stop.set()
    if _relay_wake is not None:
        _relay_wake.set()
    if _relay_task is not None:
        try:
            await _relay_task
        except Exception:  # noqa: BLE001
            pass
        _relay_task = None
