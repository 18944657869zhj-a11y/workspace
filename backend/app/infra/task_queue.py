"""RabbitMQ 任务队列：publisher confirm + mandatory return，手动 ACK，失败进 retry/DLQ。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger
from app.infra.cache import cache_delete, cache_get, cache_set, set_nx

logger = get_logger("mq")

TASK_AFTER_TURN = "task.after_turn"
TASK_MEAL_PLAN = "task.meal_plan"
TASK_WEEKLY_REPORT = "task.weekly_report"
TASK_RECOGNITION = "task.recognition"
TASK_EXPORT = "task.export"
ALL_ROUTING_KEYS = (
    TASK_AFTER_TURN,
    TASK_MEAL_PLAN,
    TASK_WEEKLY_REPORT,
    TASK_RECOGNITION,
    TASK_EXPORT,
)

QUEUE_MAIN = "ssj.tasks.main"
QUEUE_RETRY = "ssj.tasks.retry"
QUEUE_DLQ = "ssj.dead_letter"

Handler = Callable[[dict[str, Any]], Any]
_handlers: dict[str, Handler] = {}
_connection: Any = None
_channel: Any = None
_consumer_tag: str | None = None
_consume_task: asyncio.Task[None] | None = None
_session_locks: dict[str, asyncio.Lock] = {}


def register_task_handler(routing_key: str, handler: Handler) -> None:
    _handlers[routing_key] = handler


def mq_configured() -> bool:
    settings = get_settings()
    return bool(settings.mq_enabled and settings.rabbitmq_url.strip())


def lock_ttl_sec() -> int:
    return max(int(get_settings().outbox_ack_timeout_sec), 600)


async def connect() -> bool:
    """惰性连接；失败只告警，不阻断启动。"""
    global _connection, _channel
    if not mq_configured():
        return False
    if _connection is not None and not _connection.is_closed:
        return True
    try:
        import aio_pika

        settings = get_settings()
        _connection = await aio_pika.connect_robust(settings.rabbitmq_url)
        _channel = await _connection.channel(publisher_confirms=True)
        await _channel.set_qos(prefetch_count=settings.mq_worker_prefetch)
        await _declare_topology(_channel)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("RabbitMQ 连接失败，任务将降级本地执行：%s", exc)
        _connection = None
        _channel = None
        return False


async def _declare_topology(channel: Any) -> None:
    import aio_pika

    settings = get_settings()
    exchange = await channel.declare_exchange(
        settings.mq_exchange_name, aio_pika.ExchangeType.TOPIC, durable=True
    )
    main = await channel.declare_queue(QUEUE_MAIN, durable=True)
    for key in ALL_ROUTING_KEYS:
        await main.bind(exchange, routing_key=key)
    await channel.declare_queue(
        QUEUE_RETRY,
        durable=True,
        arguments={
            "x-message-ttl": settings.mq_retry_delay_ms,
            "x-dead-letter-exchange": settings.mq_exchange_name,
        },
    )
    await channel.declare_queue(QUEUE_DLQ, durable=True)


async def publish_task(routing_key: str, payload: dict[str, Any], task_id: str, retry: int = 0) -> bool:
    """confirm 成功且未被 return 才算成功。"""
    if not await connect() or _channel is None:
        return False
    import aio_pika

    settings = get_settings()
    envelope = {
        "task_id": task_id,
        "routing_key": routing_key,
        "retry": retry,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "payload": payload,
    }
    try:
        exchange = await _channel.get_exchange(settings.mq_exchange_name)
        await exchange.publish(
            aio_pika.Message(
                json.dumps(envelope, ensure_ascii=False).encode("utf-8"),
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                content_type="application/json",
            ),
            routing_key=routing_key,
            mandatory=True,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("任务发布失败 task_id=%s：%s", task_id, exc)
        return False


def _done_key(task_id: str) -> str:
    return f"mq:done:{task_id}"


def _lock_key(task_id: str) -> str:
    return f"mq:lock:{task_id}"


def _session_lock_key(session_id: str) -> str:
    return f"asst:after_turn:lock:{session_id}"


async def _acquire_session_lock(session_id: str) -> bool:
    ttl = lock_ttl_sec()
    flagged = set_nx(_session_lock_key(session_id), "1", ttl)
    if flagged is True:
        return True
    if flagged is False:
        return False
    lock = _session_locks.setdefault(session_id, asyncio.Lock())
    if lock.locked():
        return False
    await lock.acquire()
    return True


async def _release_session_lock(session_id: str) -> None:
    cache_delete(_session_lock_key(session_id))
    lock = _session_locks.get(session_id)
    if lock is not None and lock.locked():
        lock.release()


async def _run_handler(routing_key: str, payload: dict[str, Any]) -> None:
    handler = _handlers.get(routing_key)
    if handler is None:
        raise RuntimeError(f"未注册 handler: {routing_key}")
    result = handler(payload)
    if asyncio.iscoroutine(result) or isinstance(result, Awaitable):
        await result  # type: ignore[misc]


async def handle_envelope(envelope: dict[str, Any]) -> str:
    """返回 ack / retry / dlq。"""
    task_id = str(envelope.get("task_id") or "")
    routing_key = str(envelope.get("routing_key") or "")
    retry = int(envelope.get("retry") or 0)
    payload = dict(envelope.get("payload") or {})
    if cache_get(_done_key(task_id)):
        return "ack"
    locked = set_nx(_lock_key(task_id), "1", lock_ttl_sec())
    if locked is False:
        return "retry"
    session_id = str(payload.get("session_id") or "")
    got_session = True
    if routing_key == TASK_AFTER_TURN and session_id:
        got_session = await _acquire_session_lock(session_id)
        if not got_session:
            cache_delete(_lock_key(task_id))
            return "retry"
    try:
        await _run_handler(routing_key, payload)
        from app.infra.outbox import mark_acked

        mark_acked(task_id)
        cache_set(_done_key(task_id), True, ttl_sec=24 * 3600)
        return "ack"
    except Exception as exc:  # noqa: BLE001
        logger.exception("任务执行失败 task_id=%s：%s", task_id, exc)
        if retry + 1 > get_settings().mq_retry_max:
            from app.infra.outbox import mark_failed_from_dlq

            mark_failed_from_dlq(task_id, "消费重试耗尽，进入死信队列")
            return "dlq"
        return "retry"
    finally:
        cache_delete(_lock_key(task_id))
        if routing_key == TASK_AFTER_TURN and session_id and got_session:
            await _release_session_lock(session_id)


async def _publish_retry_or_dlq(envelope: dict[str, Any], dest: str) -> None:
    if _channel is None:
        return
    import aio_pika

    retry = int(envelope.get("retry") or 0) + (1 if dest == "retry" else 0)
    body = {**envelope, "retry": retry}
    queue_name = QUEUE_RETRY if dest == "retry" else QUEUE_DLQ
    await _channel.default_exchange.publish(
        aio_pika.Message(
            json.dumps(body, ensure_ascii=False).encode("utf-8"),
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
        ),
        routing_key=queue_name,
    )


async def _consume_loop() -> None:
    if _channel is None:
        return
    queue = await _channel.get_queue(QUEUE_MAIN)
    sem = asyncio.Semaphore(get_settings().mq_worker_concurrency)

    async with queue.iterator() as iterator:
        async for message in iterator:
            async with sem:
                try:
                    envelope = json.loads(message.body.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    await message.ack()
                    continue
                action = await handle_envelope(envelope)
                if action == "ack":
                    await message.ack()
                elif action == "retry":
                    await _publish_retry_or_dlq(envelope, "retry")
                    await message.ack()
                else:
                    await _publish_retry_or_dlq(envelope, "dlq")
                    await message.ack()


async def start_worker() -> None:
    global _consume_task
    if not await connect():
        return
    if _consume_task is None or _consume_task.done():
        _consume_task = asyncio.create_task(_consume_loop())


async def stop_worker() -> None:
    global _connection, _channel, _consume_task
    if _consume_task is not None:
        _consume_task.cancel()
        try:
            await _consume_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _consume_task = None
    if _channel is not None:
        await _channel.close()
        _channel = None
    if _connection is not None:
        await _connection.close()
        _connection = None
