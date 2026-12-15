"""分层缓存（内存降级）与滑动窗口限流测试。"""

from __future__ import annotations

from app.infra.cache import cache_delete, cache_get, cache_set, check_rate_limit


def test_cache_roundtrip_and_delete() -> None:
    cache_set("test:key:1", {"a": 1, "b": "ok"}, ttl_sec=60)
    assert cache_get("test:key:1") == {"a": 1, "b": "ok"}
    cache_delete("test:key:1")
    assert cache_get("test:key:1") is None


def test_rate_limit_window() -> None:
    key = "test:rl:user:999"
    assert check_rate_limit(key, limit=2, window_sec=60) is True
    assert check_rate_limit(key, limit=2, window_sec=60) is True
    assert check_rate_limit(key, limit=2, window_sec=60) is False
