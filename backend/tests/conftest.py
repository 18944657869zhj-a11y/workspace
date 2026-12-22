"""测试默认不碰线上 Redis 里的用户档案缓存。"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_profile_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    # sqlite 测试用户 id 从 1 起，和演示账号撞 key；写入会让档案页读到测试默认值
    monkeypatch.setattr("app.modules.profile.service.cache_get", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.profile.service.cache_set", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.profile.service.cache_delete", lambda *a, **k: None)
    from app.agents.orchestrator import _GRAPH_CACHE

    _GRAPH_CACHE.clear()
