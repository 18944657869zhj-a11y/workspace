"""分层缓存（内存降级）与滑动窗口限流测试。"""

from __future__ import annotations

import uuid

from app.infra.cache import cache_delete, cache_get, cache_set, check_rate_limit


def _unique_key(prefix: str) -> str:
    # Redis 真的连上后是跨进程共享的，固定 key 会被上一轮测试的残留窗口卡住
    return f"{prefix}:{uuid.uuid4().hex}"


def test_cache_roundtrip_and_delete() -> None:
    key = _unique_key("test:key")
    cache_set(key, {"a": 1, "b": "ok"}, ttl_sec=60)
    assert cache_get(key) == {"a": 1, "b": "ok"}
    cache_delete(key)
    assert cache_get(key) is None


def test_rate_limit_window() -> None:
    key = _unique_key("test:rl:user")
    assert check_rate_limit(key, limit=2, window_sec=60) is True
    assert check_rate_limit(key, limit=2, window_sec=60) is True
    assert check_rate_limit(key, limit=2, window_sec=60) is False
