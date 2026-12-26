"""测试默认不碰线上 Redis 里的用户档案缓存。"""

from __future__ import annotations

import pytest

from app.agents.understanding.understand import TurnUnderstand
from app.agents.writes.policy import WriteExtract


def understand_fixture(text: str, **fields) -> TurnUnderstand:
    slots = WriteExtract().model_dump()
    slots.update({k: v for k, v in fields.items() if k in slots or k in {"intent", "write_action", "reason"}})
    intent = str(fields.get("intent") or "guide")
    write_action = str(fields.get("write_action") or "")
    payload = {**slots, "intent": intent, "write_action": write_action, "reason": str(fields.get("reason") or "test_stub")}
    payload["action"] = write_action
    return TurnUnderstand.model_validate(payload)


_STUBS: dict[str, dict] = {
    "帮我把西红柿删了": {
        "intent": "fridge_status",
        "write_action": "delete_fridge_item",
        "name": "西红柿",
    },
    "帮我删除这个胡萝卜": {
        "intent": "fridge_status",
        "write_action": "delete_fridge_item",
        "name": "胡萝卜",
    },
    "帮我把冰箱里的榴莲删了": {
        "intent": "fridge_status",
        "write_action": "delete_fridge_item",
        "name": "榴莲",
    },
    "帮我把那两个过期的删了": {
        "intent": "fridge_status",
        "write_action": "delete_fridge_item",
        "state": "expired",
        "count": 2,
    },
    "冰箱里有什么临期的": {"intent": "fridge_status"},
    "冰箱里有什么临期的？": {"intent": "fridge_status"},
    "冰箱里有什么快过期的": {"intent": "fridge_status"},
    "冰箱里有什么临时的": {"intent": "fridge_status"},
    "今晚吃什么": {"intent": "kitchen"},
    "推荐个菜谱": {"intent": "kitchen"},
    "删除": {
        "intent": "fridge_status",
        "write_action": "delete_fridge_item",
        "state": "expired",
        "count": 2,
    },
    "1个西红柿加回去": {
        "intent": "fridge_status",
        "write_action": "add_fridge_item",
        "name": "西红柿",
        "quantity": "1个",
    },
    "把1个西红柿加回去": {
        "intent": "fridge_status",
        "write_action": "add_fridge_item",
        "name": "西红柿",
        "quantity": "1个",
    },
    "把他删了": {
        "intent": "fridge_status",
        "write_action": "delete_fridge_item",
        "name": "西红柿",
    },
    "那给他删了吧": {
        "intent": "fridge_status",
        "write_action": "delete_fridge_item",
        "name": "蛋糕",
    },
    "我晚饭吃的新疆炒米粉": {
        "intent": "meals",
        "write_action": "log_meal",
        "meal_type": "dinner",
        "foods": [{"name": "新疆炒米粉", "weight_g": 0}],
    },
    "体重改成 62": {
        "intent": "profile",
        "write_action": "patch_profile",
        "weight_kg": 62,
    },
}


@pytest.fixture(autouse=True)
def _isolate_profile_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    # sqlite 测试用户 id 从 1 起，和演示账号撞 key；写入会让档案页读到测试默认值
    monkeypatch.setattr("app.modules.profile.service.cache_get", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.profile.service.cache_set", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.profile.service.cache_delete", lambda *a, **k: None)
    from app.agents.orchestrator import _GRAPH_CACHE

    _GRAPH_CACHE.clear()


@pytest.fixture(autouse=True)
def _reset_http_clients() -> None:
    from app.llm.chat import reset_http_clients

    reset_http_clients()
    yield
    reset_http_clients()


@pytest.fixture(autouse=True)
def _stub_understand_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """理解默认走确定性桩，避免单测依赖主模型；需要验证模型路径的测试自行覆盖。"""

    def fake_understand(text: str, *, history=None, previous_workflow: str = "", draft_action: str = ""):
        blob = (text or "").strip()
        spec = dict(_STUBS.get(blob) or {})
        if blob == "删除" and isinstance(history, list):
            spec = {
                "intent": "fridge_status",
                "write_action": "delete_fridge_item",
                "state": "expired",
                "count": 2,
            }
        if not spec:
            spec = {"intent": "guide"}
        return understand_fixture(blob, **spec)

    monkeypatch.setattr("app.agents.understanding.resolver.understand_turn", fake_understand)
