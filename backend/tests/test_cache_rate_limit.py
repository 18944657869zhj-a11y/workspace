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


def test_redis_rate_limit_uses_lua_eval(monkeypatch) -> None:
    """Redis 路径走 Lua 原子脚本，由脚本决定是否写入，不在 Python 侧无条件 zadd。"""
    calls: list[tuple] = []

    class _FakeRedis:
        def eval(self, script, numkeys, key, *args):
            calls.append((script, numkeys, key, args))
            # 模拟脚本结果：第一次放行，第二次超限
            return 1 if len(calls) == 1 else 0

    monkeypatch.setattr("app.infra.cache._redis_client", _FakeRedis())
    monkeypatch.setattr("app.infra.cache._redis_checked", True)
    try:
        key = _unique_key("test:rl:lua")
        assert check_rate_limit(key, limit=2, window_sec=60) is True
        assert check_rate_limit(key, limit=2, window_sec=60) is False
        assert len(calls) == 2
        script, numkeys, called_key, args = calls[0]
        assert "ZREMRANGEBYSCORE" in script and "ZADD" in script
        assert numkeys == 1 and called_key == key
        # args = (now, window, limit, member)
        assert args[1] == 60 and args[2] == 2
    finally:
        monkeypatch.setattr("app.infra.cache._redis_client", None)
        monkeypatch.setattr("app.infra.cache._redis_checked", False)
