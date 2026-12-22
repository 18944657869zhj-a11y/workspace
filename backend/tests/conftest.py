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


@pytest.fixture(autouse=True)
def _stub_intent_classifier(monkeypatch: pytest.MonkeyPatch) -> None:
    """语义分类默认走确定性桩，避免单测依赖本机 Ollama；需要验证模型路径的测试自行覆盖。"""
    from app.agents.understanding.classify import RouteResult

    stub = {
        "帮我把西红柿删了": "fridge_status",
        "帮我把冰箱里的榴莲删了": "fridge_status",
        "冰箱里有什么临期的": "fridge_status",
        "今晚吃什么": "kitchen",
    }

    def fake_classify(text: str, *, previous_workflow: str = "", draft_action: str = "", fast: bool = True) -> RouteResult:
        return RouteResult(intent=stub.get((text or "").strip(), "guide"), reason="test_stub")

    monkeypatch.setattr("app.agents.understanding.classify.classify", fake_classify)
    # 写轮提示默认关闭（不调用小模型），需要验证的测试自行覆盖。
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify_write_hint",
        lambda text, *, intent="": "",
    )
