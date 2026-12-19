"""短期会话记忆：user_id + session_id 隔离。"""

from __future__ import annotations

from app.agents import memory as mem


def test_session_key_includes_user_and_session() -> None:
    assert mem.session_key(1, "abc") == "assistant:session:1:abc"
    assert mem.session_key(2, "abc") != mem.session_key(1, "abc")


def test_load_save_isolated_by_user(monkeypatch) -> None:
    store: dict[str, object] = {}

    def fake_get(key: str):
        return store.get(key)

    def fake_set(key: str, value: object, ttl_sec: int = 300) -> None:
        store[key] = value

    monkeypatch.setattr(mem, "cache_get", fake_get)
    monkeypatch.setattr(mem, "cache_set", fake_set)

    mem.save_session(
        1,
        "s1",
        messages=[{"role": "user", "content": "hi"}],
        active_workflow="guide",
    )
    mem.save_session(
        2,
        "s1",
        messages=[{"role": "user", "content": "other"}],
        active_workflow="fridge_status",
    )

    a = mem.load_session(1, "s1")
    b = mem.load_session(2, "s1")
    assert a["messages"][0]["content"] == "hi"
    assert b["messages"][0]["content"] == "other"
    assert a["active_workflow"] == "guide"
    assert b["active_workflow"] == "fridge_status"


def test_append_turn_trims() -> None:
    history: list[dict] = []
    for i in range(30):
        history = mem.append_turn(history, user_text=f"u{i}", assistant_text=f"a{i}")
    assert len(history) == mem._MAX_MESSAGES
    assert history[0]["content"] == "u10"
