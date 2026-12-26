"""分层缓存与滑动窗口限流：优先使用 Redis，未配置或不可达时自动降级为进程内 TTL 缓存。

这样开发/单机测试无需强依赖 Redis 进程即可启动，生产环境配置 REDIS_URL 即刻切换为分布式缓存。
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger("cache")

# 进程内降级缓存：key -> (单调过期时间戳, JSON 字符串)
_lock = threading.Lock()
_mem_cache: dict[str, tuple[float, str]] = {}
# 进程内限流窗口：key -> 请求时间戳队列
_mem_rate: dict[str, deque[float]] = {}
_redis_client: Any = None
# 只探测一次 Redis 可用性，避免每次缓存操作都重连
_redis_checked = False


def _get_redis() -> Any | None:
    global _redis_client, _redis_checked
    if _redis_checked:
        return _redis_client
    _redis_checked = True
    url = get_settings().redis_url.strip()
    if not url:
        return None
    try:
        import redis  # type: ignore[import-not-found]

        client = redis.from_url(url, decode_responses=True, socket_connect_timeout=1.5, protocol=2)
        client.ping()
        _redis_client = client
        logger.info("Redis 缓存已连接：%s", url)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Redis 不可用，降级为进程内缓存：%s", exc)
        _redis_client = None
    return _redis_client


def cache_get(key: str) -> Any | None:
    client = _get_redis()
    if client is not None:
        try:
            raw = client.get(key)
            return json.loads(raw) if raw is not None else None
        except Exception:  # noqa: BLE001
            pass
    # Redis 读失败也静默降级到进程内缓存，不因缓存故障影响主业务
    now = time.monotonic()
    with _lock:
        entry = _mem_cache.get(key)
        if not entry:
            return None
        expires_at, raw = entry
        if expires_at < now:
            _mem_cache.pop(key, None)
            return None
        return json.loads(raw)


def cache_set(key: str, value: Any, ttl_sec: int = 300) -> None:
    raw = json.dumps(value, ensure_ascii=False)
    client = _get_redis()
    if client is not None:
        try:
            client.setex(key, ttl_sec, raw)
            return
        except Exception:  # noqa: BLE001
            pass
    with _lock:
        _mem_cache[key] = (time.monotonic() + ttl_sec, raw)


def set_nx(key: str, value: str, ttl_sec: int) -> bool | None:
    """SET NX PX/EX：True 抢到，False 已被占用，None 表示 Redis 不可用。"""
    client = _get_redis()
    if client is None:
        return None
    try:
        return bool(client.set(key, value, nx=True, ex=ttl_sec))
    except Exception:  # noqa: BLE001
        return None


def cache_delete(key: str) -> None:
    client = _get_redis()
    if client is not None:
        try:
            client.delete(key)
        except Exception:  # noqa: BLE001
            pass
    with _lock:
        _mem_cache.pop(key, None)


def redis_ready() -> bool:
    """健康探活：没配 Redis 视为正常（已降级进程内缓存），配了就要能 ping 通。"""
    client = _get_redis()
    if client is None:
        return not get_settings().redis_url.strip()
    try:
        return bool(client.ping())
    except Exception:  # noqa: BLE001
        return False


# 滑动窗口限流 Lua：检查与写入原子执行，超限时不写入，避免被拒请求继续延长窗口
_RATE_LIMIT_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
    return 0
end
redis.call('ZADD', key, now, member)
redis.call('EXPIRE', key, window)
return 1
"""


def check_rate_limit(key: str, limit: int, window_sec: int = 60) -> bool:
    """滑动窗口限流：返回 True 表示允许放行，False 表示超限。"""
    if limit <= 0:
        return True
    now = time.time()
    client = _get_redis()
    # Redis 侧用 ZSET + Lua 原子实现滑动窗口：先删窗口外旧记录，未超限才记录本次请求
    if client is not None:
        try:
            member = f"{now}:{time.monotonic_ns()}"
            allowed = client.eval(
                _RATE_LIMIT_LUA, 1, key, now, window_sec, limit, member
            )
            return bool(int(allowed))
        except Exception:  # noqa: BLE001
            pass
    with _lock:
        q = _mem_rate.setdefault(key, deque())
        cutoff = now - window_sec
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True
