"""短期会话记忆：user_id + session_id 隔离，以及窗口/摘要过滤。"""

from __future__ import annotations

import pytest

from app.agents import memory as mem
from app.agents.kernel.runtime import checkpoint_incomplete


def test_session_key_includes_user_and_session() -> None:
    assert mem.session_key(1, "abc") == "assistant:session:1:abc"
    assert mem.session_key(2, "abc") != mem.session_key(1, "abc")
    assert mem.checkpoint_thread_id(1, "abc") == "1:abc"
    assert mem.checkpoint_thread_id(2, "abc") != mem.checkpoint_thread_id(1, "abc")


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


def test_append_turn_keeps_full_ledger() -> None:
    history: list[dict] = []
    for i in range(30):
        history = mem.append_turn(history, user_text=f"u{i}", assistant_text=f"a{i}")
    assert len(history) == 60
    assert history[0]["content"] == "u0"


def test_window_and_redis_trim() -> None:
    history: list[dict] = []
    for i in range(20):
        history = mem.append_turn(history, user_text=f"u{i}", assistant_text=f"a{i}")
    window = mem.window_messages(history)
    assert len(window) == mem._MAX_MESSAGES
    assert window[0]["content"] == "u8"


def test_summary_filter_drops_chitchat_and_volatile() -> None:
    kept = mem.filter_messages_for_summary(
        [
            {"role": "user", "content": "你好"},
            {"role": "user", "content": "我不吃香菜"},
            {"role": "assistant", "content": "冰箱里牛奶快过期了"},
            {"role": "assistant", "content": "这个问题更偏医疗诊断，我没法替代医生"},
            {"role": "user", "content": "晚餐清淡一点"},
        ]
    )
    texts = [m["content"] for m in kept]
    assert "我不吃香菜" in texts
    assert "晚餐清淡一点" in texts
    assert "你好" not in texts
    assert all("冰箱" not in t for t in texts)
    assert all("没法替代医生" not in t for t in texts)


def test_needs_summary_after_window() -> None:
    assert mem.needs_summary(24) is False
    assert mem.needs_summary(25) is True


def test_pack_always_keeps_safety() -> None:
    packed = mem.pack_model_messages(
        window=[{"role": "user", "content": "以前的问题"}, {"role": "assistant", "content": "以前的回答"}],
        user_text="今晚吃什么",
        safety_text="用户健康档案（必须遵守）：过敏原=花生。",
        summary="用户不吃香菜",
    )
    assert packed[0]["role"] == "system"
    assert mem.today_text() in packed[0]["content"]
    assert "花生" in packed[0]["content"]
    assert "不吃香菜" in packed[0]["content"]
    assert packed[-1] == {"role": "user", "content": "今晚吃什么"}


def test_memory_write_rejects_medical_and_fridge() -> None:
    assert mem.allow_memory_write("taste", "喜欢清淡") is True
    assert mem.allow_memory_write("other", "确诊糖尿病") is False
    assert mem.allow_memory_write("habit", "冰箱还有牛奶") is False


def test_profile_conflict_blocks_liked_allergen() -> None:
    profile = {"allergens": ["花生"], "avoid_foods": []}
    assert mem.memory_conflicts_profile("喜欢花生酱", profile) is True
    assert mem.memory_conflicts_profile("喜欢清淡", profile) is False


def test_checkpoint_incomplete() -> None:
    class _Snap:
        def __init__(self, nxt):
            self.next = nxt

    assert checkpoint_incomplete(_Snap(("guide",))) is True
    assert checkpoint_incomplete(_Snap(())) is False


def test_run_assistant_resumes_incomplete_checkpoint(monkeypatch) -> None:
    import asyncio

    from langchain_core.messages import AIMessage

    from app.agents.kernel.runtime import run_assistant

    calls: dict = {}

    class _Snap:
        next = ("guide",)
        values = {"messages": []}

    class _Graph:
        async def aget_state(self, config):
            return _Snap()

        async def ainvoke(self, payload, config=None, version=None):
            calls["payload"] = payload
            return {"messages": [AIMessage(content="续跑成功")], "active_workflow": "guide"}

    monkeypatch.setattr("app.agents.orchestrator.build_assistant_graph", lambda *a, **k: _Graph())
    out = asyncio.run(
        run_assistant(
            user_id=1,
            session_id="s1",
            packed_messages=[{"role": "user", "content": "hi"}],
            checkpointer=object(),
            thread_id="1:s1",
        )
    )
    assert calls["payload"] is None
    assert out["answer"] == "续跑成功"


def test_run_assistant_clears_finished_checkpoint(monkeypatch) -> None:
    import asyncio

    from langchain_core.messages import AIMessage

    from app.agents.kernel.runtime import run_assistant

    calls: dict = {}

    class _Snap:
        next = ()
        values = {"messages": ["old"]}

    class _Saver:
        async def adelete_thread(self, thread_id: str) -> None:
            calls["deleted"] = thread_id

    class _Graph:
        async def aget_state(self, config):
            return _Snap()

        async def ainvoke(self, payload, config=None, version=None):
            calls["payload"] = payload
            return {"messages": [AIMessage(content="新一轮")], "active_workflow": "guide"}

    monkeypatch.setattr("app.agents.orchestrator.build_assistant_graph", lambda *a, **k: _Graph())
    out = asyncio.run(
        run_assistant(
            user_id=1,
            session_id="s1",
            packed_messages=[{"role": "user", "content": "今晚吃什么"}],
            checkpointer=_Saver(),
            thread_id="1:s1",
        )
    )
    assert calls["deleted"] == "1:s1"
    assert calls["payload"]["messages"][-1].content == "今晚吃什么"
    assert out["answer"] == "新一轮"


@pytest.fixture
def db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.infra.db import Base
    from app.infra import tables  # noqa: F401

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
        session.commit()
    finally:
        session.close()
        engine.dispose()


def _user(db, name: str):
    from app.infra.tables import User

    row = User(username=name, password_hash="x")
    db.add(row)
    db.flush()
    return row


def test_db_history_isolated_and_full(db) -> None:
    from app.common.exceptions import AppException
    from app.infra.tables import AssistantMessage
    from app.modules.assistant.service import AssistantService

    a, b = _user(db, "iso_a"), _user(db, "iso_b")
    svc = AssistantService(db)
    session = svc.create_session(a.id)
    for i in range(16):
        svc.repo.add_message(
            AssistantMessage(session_id=session["session_id"], user_id=a.id, role="user", content=f"u{i}")
        )
        svc.repo.add_message(
            AssistantMessage(session_id=session["session_id"], user_id=a.id, role="assistant", content=f"a{i}")
        )
    hist = svc.get_history(a.id, session["session_id"])
    assert len(hist["messages"]) == 32
    assert hist["messages"][0]["content"] == "u0"
    with pytest.raises(AppException) as exc:
        svc.get_history(b.id, session["session_id"])
    assert exc.value.status_code == 404
    assert svc.repo.list_messages(b.id, session["session_id"]) == []


def test_chat_backfill_reflect_and_skip_duplicate_user(db, monkeypatch) -> None:
    import asyncio

    from app.modules.assistant.service import AssistantService

    user = _user(db, "chat_u")
    svc = AssistantService(db)
    session = svc.create_session(user.id)
    sid = session["session_id"]
    seen: dict = {}

    async def fake_stream(**kwargs):
        seen["packed"] = kwargs["packed_messages"]
        yield ("result", {"answer": "记下了", "intent": "chat", "active_workflow": "guide", "sources": [], "meta": {}})

    monkeypatch.setattr("app.modules.assistant.service.stream_assistant", fake_stream)
    monkeypatch.setattr(
        "app.modules.assistant.service.ProfileService.get_profile",
        lambda self, uid: {"allergens": ["花生"], "avoid_foods": ["香菜"], "preferences": [], "goal": "balanced"},
    )
    monkeypatch.setattr("app.modules.assistant.service.load_session", lambda *a, **k: {"messages": [], "active_workflow": "", "previous_workflow": ""})
    monkeypatch.setattr("app.modules.assistant.service.save_session", lambda *a, **k: None)
    monkeypatch.setattr(
        "app.modules.assistant.service.reflect_memories",
        lambda **k: [{"kind": "taste", "content": "喜欢豆浆"}],
    )
    monkeypatch.setattr("app.modules.assistant.service.AssistantService._schedule_after_turn", lambda *a, **k: None)

    async def chat_once(text: str, session_id: str) -> None:
        async for _ in svc.chat_stream(user.id, text, session_id=session_id):
            pass

    asyncio.run(chat_once("我喝豆浆", sid))
    hist = svc.get_history(user.id, sid)
    assert [m["content"] for m in hist["messages"]] == ["我喝豆浆", "记下了"]
    assert "花生" in seen["packed"][0]["content"]
    svc._maybe_remember(
        user.id,
        sid,
        "我喝豆浆",
        "记下了",
        {"allergens": ["花生"], "avoid_foods": ["香菜"], "preferences": [], "goal": "balanced"},
    )
    assert svc.repo.list_memories(user.id) == []
    assert svc.repo.list_memory_rows(user.id, statuses=("candidate",))[0].content == "喜欢豆浆"

    asyncio.run(chat_once("豆浆配什么", sid))
    packed_text = " ".join(m["content"] for m in seen["packed"])
    assert "我喝豆浆" in packed_text
    assert "记下了" in packed_text

    from app.infra.tables import AssistantMessage

    resume_sid = svc.create_session(user.id)["session_id"]
    svc.repo.add_message(
        AssistantMessage(session_id=resume_sid, user_id=user.id, role="user", content="刚才那句还在吗")
    )
    asyncio.run(chat_once("刚才那句还在吗", resume_sid))
    resume_hist = svc.get_history(user.id, resume_sid)
    assert [m["content"] for m in resume_hist["messages"]] == ["刚才那句还在吗", "记下了"]
