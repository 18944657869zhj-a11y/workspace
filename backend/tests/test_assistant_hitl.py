"""HITL、档案合并、方案预览：不打真实模型。"""

from __future__ import annotations

import asyncio
from datetime import date

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.kernel.runtime import interrupt_payload, snapshot_interrupts
from app.common.exceptions import AppException
from app.infra.db import Base
from app.infra import tables  # noqa: F401
from app.infra.tables import FridgeItem, Meal, MealItem, MealPlan, MealPlanItem, User, UserMemory
from app.modules.assistant.hitl import enrich_interrupt
from app.modules.assistant.service import AssistantService
from app.modules.meal_plan.service import MealPlanService
from app.modules.profile.service import ProfileService


@pytest.fixture
def db():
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
    row = User(username=name, password_hash="x")
    db.add(row)
    db.flush()
    return row


def test_interrupt_payload_reads_action_requests() -> None:
    class _Item:
        id = "i1"
        value = {
            "action_requests": [{"name": "patch_profile", "args": {"weight_kg": 62}}],
            "review_configs": [],
        }

    packed = interrupt_payload((_Item(),))
    assert packed["action_requests"][0]["name"] == "patch_profile"


def test_leaked_graph_interrupt_is_converted_to_card(monkeypatch) -> None:
    """回归：GraphInterrupt 穿透到运行时层时按确认卡返回，而不是 500/SSE error。"""
    from langgraph.errors import GraphInterrupt
    from langgraph.types import Interrupt

    from app.agents.kernel.runtime import _interrupts_from_exc, run_assistant

    item = Interrupt(
        value={"action_requests": [{"name": "log_meal", "args": {"meal_type": "dinner"}}]},
        id="i1",
    )
    assert _interrupts_from_exc(GraphInterrupt((item,))) == (item,)

    class _LeakyGraph:
        def invoke(self, *args, **kwargs):
            raise GraphInterrupt((item,))

    monkeypatch.setattr("app.agents.orchestrator.build_assistant_graph", lambda *a, **k: _LeakyGraph())
    out = asyncio.run(
        run_assistant(
            user_id=1,
            session_id="leak-s",
            packed_messages=[{"role": "user", "content": "我晚饭吃的新疆炒米粉"}],
            tools=[],
            checkpointer=None,
        )
    )
    assert out["interrupted"] is True
    assert out["interrupt"]["action_requests"][0]["name"] == "log_meal"


def test_snapshot_interrupts_falls_back_to_tasks() -> None:
    class _Task:
        interrupts = ("hitl",)

    class _Snap:
        interrupts = ()
        tasks = (_Task(),)

    assert snapshot_interrupts(_Snap()) == ("hitl",)


def test_patch_profile_keeps_allergens(db, monkeypatch) -> None:
    monkeypatch.setattr("app.modules.profile.service.cache_get", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.profile.service.cache_set", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.profile.service.cache_delete", lambda *a, **k: None)
    user = _user(db, "profile_u")
    svc = ProfileService(db)
    svc.update_profile(
        user.id,
        __import__("app.modules.profile.schemas", fromlist=["ProfileUpdateIn"]).ProfileUpdateIn(
            nickname="青小橙",
            gender="female",
            age=28,
            height_cm=165,
            weight_kg=58,
            activity_level="light",
            goal="balanced",
            allergens=["花生"],
            avoid_foods=["香菜"],
            preferences=["清淡"],
        ),
    )
    out = svc.patch_profile(user.id, {"weight_kg": 62, "avoid_foods_remove": ["香菜"]})
    assert out["weight_kg"] == 62
    assert out["allergens"] == ["花生"]
    assert out["avoid_foods"] == []
    assert out["height_cm"] == 165


def _stream_events(svc: AssistantService, user_id: int, message: str, sid: str) -> list[dict]:
    async def collect():
        return [ev async for ev in svc.chat_stream(user_id=user_id, message=message, session_id=sid)]

    return asyncio.run(collect())


def test_chat_interrupt_does_not_finish_turn(db, monkeypatch) -> None:
    user = _user(db, "hitl_u")
    svc = AssistantService(db)
    sid = svc.create_session(user.id)["session_id"]

    async def fake_stream(**kwargs):
        yield ("interrupt", {"action_requests": [{"name": "patch_profile", "args": {"weight_kg": 62}}]})

    monkeypatch.setattr("app.modules.assistant.service.stream_assistant", fake_stream)
    monkeypatch.setattr(
        "app.modules.assistant.service.ProfileService.get_profile",
        lambda self, uid: {"allergens": [], "avoid_foods": [], "preferences": [], "goal": "balanced"},
    )
    monkeypatch.setattr(
        "app.modules.assistant.service.load_session",
        lambda *a, **k: {"messages": [], "active_workflow": "", "previous_workflow": ""},
    )
    events = _stream_events(svc, user.id, "体重改成 62", sid)
    assert any(ev.get("type") == "interrupt" for ev in events)
    hist = svc.get_history(user.id, sid)
    assert [m["role"] for m in hist["messages"]] == ["user"]


def test_pending_blocks_new_chat(db, monkeypatch) -> None:
    user = _user(db, "block_u")
    svc = AssistantService(db, checkpointer=object())
    sid = svc.create_session(user.id)["session_id"]

    async def fake_pending(**kwargs):
        return {"action_requests": [{"name": "add_fridge_item"}]}

    monkeypatch.setattr("app.modules.assistant.service.pending_interrupt", fake_pending)
    with pytest.raises(AppException) as exc:
        _stream_events(svc, user.id, "再问一句", sid)
    assert exc.value.status_code == 409


def test_normalize_accepts_edit_decision(db) -> None:
    user = _user(db, "edit_u")
    svc = AssistantService(db)
    pending = {"action_requests": [{"name": "add_fridge_item", "args": {"name": "西红柿"}}]}
    out = svc._normalize_decisions(
        user.id,
        [{"type": "edit", "edited_action": {"name": "add_fridge_item", "args": {"name": "番茄", "quantity": "2 个"}}}],
        pending,
    )
    assert out[0]["type"] == "edit"
    assert out[0]["edited_action"]["args"]["name"] == "番茄"


def test_resume_rejects_other_user(db) -> None:
    a, b = _user(db, "own_a"), _user(db, "own_b")
    svc = AssistantService(db)
    sid = svc.create_session(a.id)["session_id"]

    async def collect():
        return [ev async for ev in svc.resume_stream(b.id, sid, [{"type": "approve"}])]

    with pytest.raises(AppException) as exc:
        asyncio.run(collect())
    assert exc.value.status_code == 404


def test_finish_turn_discards_conflict_memory(db, monkeypatch) -> None:
    user = _user(db, "mem_u")
    svc = AssistantService(db)
    sid = svc.create_session(user.id)["session_id"]
    svc.repo.add_memory(
        user_id=user.id, target="user", kind="taste", content="喜欢花生酱", source_session_id=sid
    )

    async def fake_stream(**kwargs):
        yield ("result", {"answer": "已更新", "intent": "profile", "active_workflow": "profile", "sources": [], "meta": {}})

    monkeypatch.setattr("app.modules.assistant.service.stream_assistant", fake_stream)
    monkeypatch.setattr(
        "app.modules.assistant.service.ProfileService.get_profile",
        lambda self, uid: {"allergens": ["花生"], "avoid_foods": [], "preferences": [], "goal": "balanced"},
    )
    monkeypatch.setattr(
        "app.modules.assistant.service.load_session",
        lambda *a, **k: {"messages": [], "active_workflow": "", "previous_workflow": ""},
    )
    monkeypatch.setattr("app.modules.assistant.service.save_session", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.assistant.service.reflect_memories", lambda **k: [])
    monkeypatch.setattr("app.modules.assistant.service.AssistantService._schedule_after_turn", lambda *a, **k: None)
    _stream_events(svc, user.id, "我对花生过敏", sid)
    svc._discard_conflict_memories(
        user.id,
        {"allergens": ["花生"], "avoid_foods": [], "preferences": [], "goal": "balanced"},
    )
    left = db.scalars(select(UserMemory).where(UserMemory.user_id == user.id, UserMemory.is_deleted.is_(False))).all()
    assert left == []


def test_meal_plan_preview_does_not_persist(db, monkeypatch) -> None:
    monkeypatch.setattr("app.modules.profile.service.cache_get", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.profile.service.cache_set", lambda *a, **k: None)
    user = _user(db, "plan_u")

    async def fake_day(day_index, *args, **kwargs):
        return [
            {
                "day_index": day_index,
                "meal_type": "lunch",
                "dish_name": "清炒时蔬",
                "ingredients": ["青菜"],
                "calories": 200,
                "protein_g": 8,
                "fat_g": 6,
                "carbs_g": 20,
                "tip": "清淡",
            }
        ]

    monkeypatch.setattr("app.modules.meal_plan.service._generate_single_day", fake_day)
    draft = asyncio.run(MealPlanService(db).preview_generate(user.id, plan_type="day", use_fridge=False))
    assert draft["draft"] is True
    assert db.scalars(select(MealPlan).where(MealPlan.user_id == user.id)).all() == []
    saved = MealPlanService(db).save_plan(user.id, draft)
    assert saved["days"][0]["meals"][0]["dish_name"] == "清炒时蔬"
    assert len(db.scalars(select(MealPlan).where(MealPlan.user_id == user.id)).all()) == 1


def test_enrich_marks_missing_targets(db) -> None:
    user = _user(db, "card_u")
    fridge = FridgeItem(user_id=user.id, name="胡萝卜", quantity="1 份", category="蔬果")
    db.add(fridge)
    meal = Meal(user_id=user.id, meal_date=date.today(), meal_type="lunch", source="assistant")
    meal.items = [MealItem(name="番茄炒蛋", category="肉蛋", weight_g=200)]
    db.add(meal)
    db.flush()
    svc = AssistantService(db)

    found = enrich_interrupt(
        db,
        user.id,
        {"action_requests": [{"name": "delete_fridge_item", "args": {"item_id": fridge.id}}]},
    )
    assert found["action_requests"][0]["current"]["name"] == "胡萝卜"
    assert not found["action_requests"][0].get("missing_target")

    from app.infra.cache import cache_delete
    from app.tools.draft import plan_draft_key

    cache_delete(plan_draft_key(user.id))
    missing = enrich_interrupt(
        db,
        user.id,
        {"action_requests": [
            {"name": "delete_fridge_item", "args": {"item_id": 5}},
            {"name": "update_fridge_item", "args": {"item_id": 5, "expiry_date": "2026-12-22"}},
            {"name": "delete_meal", "args": {"meal_id": 999}},
            {"name": "clone_meal", "args": {"meal_id": meal.id}},
            {"name": "save_meal_plan", "args": {"draft": {}}},
            {"name": "patch_profile", "args": {"weight_kg": None}},
            {"name": "add_fridge_item", "args": {"name": ""}},
        ]},
    )
    rows = { (row["name"], row["args"].get("item_id") or row["args"].get("meal_id")): row for row in missing["action_requests"] }
    assert rows[("delete_fridge_item", 5)]["missing_target"] is True
    assert rows[("update_fridge_item", 5)]["missing_target"] is True
    assert rows[("delete_meal", 999)]["missing_target"] is True
    assert missing["action_requests"][3]["current"]["items"][0]["name"] == "番茄炒蛋"
    assert missing["action_requests"][4]["missing_target"] is True
    assert missing["action_requests"][5]["missing_target"] is True
    assert missing["action_requests"][6]["missing_target"] is True

    from app.tools.draft import remember_plan_draft

    remember_plan_draft(
        user.id,
        {"plan_type": "day", "days": [{"day_index": 1, "meals": [{"meal_type": "lunch", "dish_name": "清炒时蔬"}]}]},
    )
    recovered = enrich_interrupt(
        db,
        user.id,
        {"action_requests": [{"name": "save_meal_plan", "args": {"draft": {"meals": []}}}]},
    )
    assert recovered["action_requests"][0]["args"]["draft"]["days"][0]["meals"][0]["dish_name"] == "清炒时蔬"
    assert not recovered["action_requests"][0].get("missing_target")
    filled = svc._normalize_decisions(
        user.id,
        [{"type": "approve"}],
        recovered,
    )
    assert filled[0]["type"] == "edit"
    assert filled[0]["edited_action"]["args"]["draft"]["days"]


def test_begin_turn_commits_user_message_before_graph(db, monkeypatch) -> None:
    user = _user(db, "commit_u")
    svc = AssistantService(db)
    sid = svc.create_session(user.id)["session_id"]
    seen = {"committed": False}

    async def fake_stream(**kwargs):
        from sqlalchemy import select
        from app.infra.tables import AssistantMessage

        rows = db.scalars(select(AssistantMessage).where(AssistantMessage.session_id == sid)).all()
        seen["committed"] = any(m.role == "user" and m.content == "先落库" for m in rows)
        yield ("result", {"answer": "好", "intent": "guide", "active_workflow": "guide", "sources": [], "meta": {}})

    monkeypatch.setattr("app.modules.assistant.service.stream_assistant", fake_stream)
    monkeypatch.setattr(
        "app.modules.assistant.service.ProfileService.get_profile",
        lambda self, uid: {"allergens": [], "avoid_foods": [], "preferences": [], "goal": "balanced"},
    )
    monkeypatch.setattr(
        "app.modules.assistant.service.load_session",
        lambda *a, **k: {"messages": [], "active_workflow": "", "previous_workflow": ""},
    )
    monkeypatch.setattr("app.modules.assistant.service.save_session", lambda *a, **k: None)
    monkeypatch.setattr("app.modules.assistant.service.AssistantService._schedule_after_turn", lambda *a, **k: None)
    _stream_events(svc, user.id, "先落库", sid)
    assert seen["committed"] is True


def test_disconnect_keeps_committed_user_message(db, monkeypatch) -> None:
    user = _user(db, "drop_u")
    svc = AssistantService(db)
    sid = svc.create_session(user.id)["session_id"]

    async def fake_stream(**kwargs):
        yield ("delta", "半")
        yield ("delta", "截")
        yield ("result", {"answer": "不该写完", "intent": "guide", "active_workflow": "guide", "sources": [], "meta": {}})

    monkeypatch.setattr("app.modules.assistant.service.stream_assistant", fake_stream)
    monkeypatch.setattr(
        "app.modules.assistant.service.ProfileService.get_profile",
        lambda self, uid: {"allergens": [], "avoid_foods": [], "preferences": [], "goal": "balanced"},
    )
    monkeypatch.setattr(
        "app.modules.assistant.service.load_session",
        lambda *a, **k: {"messages": [], "active_workflow": "", "previous_workflow": ""},
    )
    async def cut():
        agen = svc.chat_stream(user_id=user.id, message="断连也不丢", session_id=sid)
        await agen.__anext__()
        await agen.aclose()

    asyncio.run(cut())
    hist = svc.get_history(user.id, sid)
    assert [m["role"] for m in hist["messages"]] == ["user"]
    assert hist["messages"][0]["content"] == "断连也不丢"
