"""写入固定节点：查真实对象、确认后落库。不打真实模型。"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.kernel.streams import buffer_write_turn
from app.agents.kernel.runtime import stream_assistant
from app.agents.writes.extract import (
    catalog_fridge_category,
    fridge_quantity,
    fill_meal_weights,
    match_fridge_item,
    match_meal,
    relative_weight_kg,
)
from app.agents.writes.policy import WriteExtract
from app.agents.writes.flow import (
    last_write_draft,
    prepare_write,
    remember_write_draft,
    run_write,
)
from app.infra.db import Base
from app.infra import tables  # noqa: F401
from app.infra.tables import FridgeItem, Meal, MealItem, User
from langchain_core.messages import HumanMessage
from app.tools.assistant import build_assistant_tools


def _slots(**fields):
    data = WriteExtract().model_dump()
    data.update(fields)
    return data


def _write_state(user_id: int, session_id: str, text: str, action: str, **fields):
    return {
        "user_id": user_id,
        "session_id": session_id,
        "intent": fields.pop("intent", "fridge_status"),
        "messages": [HumanMessage(content=text)],
        "intent_decision": {
            "write_action": action,
            "slots": _slots(action=action, **fields),
        },
        "forced_write_action": action,
    }


def _db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    return engine, session


def test_write_turn_separates_query_and_write() -> None:
    from app.agents.understanding.resolver import resolve_turn

    assert resolve_turn("帮我把西红柿删了").write_action == "delete_fridge_item"
    assert resolve_turn("1个西红柿加回去").write_action == "add_fridge_item"
    assert resolve_turn("1个西红柿加回去").slots["name"] == "西红柿"
    assert not resolve_turn("冰箱里有什么临期的").write_action
    assert not resolve_turn("冰箱里有什么临期的？").write_action


def test_match_fridge_uses_live_name_not_seq() -> None:
    items = [
        {"id": 26, "name": "西红柿", "seq": 1},
        {"id": 29, "name": "胡萝卜", "seq": 2},
    ]
    hit = match_fridge_item(items, "胡萝卜")
    assert hit and hit["id"] == 29
    assert match_fridge_item(items, "") is None
    assert match_fridge_item(items, "牛奶") is None


def test_match_meal_by_day_and_type() -> None:
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    meals = [
        {
            "meal_id": 9,
            "meal_date": yesterday,
            "meal_type": "lunch",
            "items": [{"name": "番茄"}],
        }
    ]
    hit = match_meal(meals, meal_date=yesterday, meal_type="lunch")
    assert hit and hit["meal_id"] == 9


def test_prepare_add_colloquial_and_followup() -> None:
    engine, db = _db()
    try:
        user = User(username="write_add", password_hash="x")
        db.add(user)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        tomato = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="帮我加个西红柿",
                tools=tools,
                user_id=user.id,
                forced_action="add_fridge_item",
                extracted=_slots(name="西红柿", quantity="1"),
            )
        )
        assert tomato["name"] == "add_fridge_item"
        assert tomato["args"]["name"] == "西红柿"
        assert tomato["args"]["quantity"] == "1"
        assert tomato["args"]["category"] == "蔬果"
        egg = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="加个鸡蛋吧",
                tools=tools,
                user_id=user.id,
                forced_action="add_fridge_item",
                extracted=_slots(name="鸡蛋"),
            )
        )
        assert egg["args"]["name"] == "鸡蛋"
        assert egg["args"]["quantity"] == "1"
        assert egg["args"]["category"] == "肉蛋"
        milk = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="帮我把这个物品加进去",
                tools=tools,
                user_id=user.id,
                forced_action="add_fridge_item",
                extracted=_slots(name="牛奶"),
            )
        )
        assert milk["name"] == "add_fridge_item"
        assert milk["args"]["name"] == "牛奶"
        missing = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="你能添加食材吗",
                tools=tools,
                user_id=user.id,
                forced_action="add_fridge_item",
                extracted=_slots(),
            )
        )
        assert missing.get("ask")
        assert "食材名称" in missing["ask"]
        milk_buy = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="买了盒牛奶放到冰箱",
                tools=tools,
                user_id=user.id,
                cache_text="买了盒牛奶放到冰箱",
                forced_action="add_fridge_item",
                extracted=_slots(name="牛奶"),
            )
        )
        assert milk_buy["args"]["name"] == "牛奶"
        add_back = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="1个西红柿加回去",
                tools=tools,
                user_id=user.id,
                forced_action="add_fridge_item",
                extracted=_slots(name="西红柿", quantity="1个"),
            )
        )
        assert add_back["args"]["name"] == "西红柿"
        assert add_back["args"]["quantity"] == "1"
    finally:
        db.close()
        engine.dispose()


def test_prepare_delete_and_approve_writes_real_id(monkeypatch) -> None:
    engine, db = _db()
    try:
        user = User(username="write_u", password_hash="x")
        db.add(user)
        db.flush()
        carrot = FridgeItem(user_id=user.id, name="胡萝卜", quantity="1 份", category="蔬果")
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="2 个", category="蔬果")
        db.add_all([carrot, tomato])
        db.flush()
        tools = build_assistant_tools(db, user.id)
        prepared = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="帮我删除这个胡萝卜",
                tools=tools,
                user_id=user.id,
                forced_action="delete_fridge_item",
                extracted=_slots(name="胡萝卜"),
            )
        )
        assert prepared["name"] == "delete_fridge_item"
        assert prepared["args"]["item_id"] == carrot.id
        assert prepared["interrupt"]["action_requests"][0]["args"]["item_id"] == carrot.id

        captured: dict = {}

        def fake_interrupt(payload):
            captured["payload"] = payload
            return {"decisions": [{"type": "approve"}]}

        monkeypatch.setattr("app.agents.writes.flow.interrupt", fake_interrupt)
        out = asyncio.run(
            run_write(
                _write_state(user.id, "s1", "帮我删除这个胡萝卜", "delete_fridge_item", name="胡萝卜"),
                tools,
            )
        )
        assert captured["payload"]["action_requests"][0]["name"] == "delete_fridge_item"
        assert out["write_handled"] is True
        left = [row.name for row in db.scalars(select(FridgeItem).where(FridgeItem.user_id == user.id, FridgeItem.is_deleted.is_(False)))]
        assert "胡萝卜" not in left
        assert "西红柿" in left
    finally:
        db.close()
        engine.dispose()


def test_reject_does_not_delete_meal(monkeypatch) -> None:
    engine, db = _db()
    try:
        user = User(username="write_meal", password_hash="x")
        db.add(user)
        db.flush()
        meal = Meal(
            user_id=user.id,
            meal_date=date.today() - timedelta(days=1),
            meal_type="lunch",
            source="assistant",
        )
        meal.items = [MealItem(name="番茄", category="蔬果", weight_g=200)]
        db.add(meal)
        db.flush()
        tools = build_assistant_tools(db, user.id)

        def fake_interrupt(_payload):
            return {"decisions": [{"type": "reject"}]}

        monkeypatch.setattr("app.agents.writes.flow.interrupt", fake_interrupt)
        out = asyncio.run(
            run_write(
                _write_state(
                    user.id,
                    "s2",
                    "删除昨天的午餐",
                    "delete_meal",
                    intent="meals",
                    meal_date=(date.today() - timedelta(days=1)).isoformat(),
                    meal_type="lunch",
                ),
                tools,
            )
        )
        assert "已取消" in out["messages"][0].content
        assert db.get(Meal, meal.id).is_deleted is False
    finally:
        db.close()
        engine.dispose()


def test_meal_foods_use_catalog_portion_and_keep_followup() -> None:
    foods = [{"name": "肉包", "weight_g": 0, "count": 1}, {"name": "鸡蛋", "weight_g": 0, "count": 2}]
    filled = fill_meal_weights(foods)
    egg = next(item for item in filled if item["name"] == "鸡蛋")
    assert egg["weight_g"] == 100
    engine, db = _db()
    try:
        user = User(username="write_meal_log", password_hash="x")
        db.add(user)
        db.flush()
        prepared = asyncio.run(
            prepare_write(
                intent="meals",
                text="帮我记录一下早餐\n早餐吃了一个包子，两个鸡蛋",
                tools=build_assistant_tools(db, user.id),
                user_id=user.id,
                forced_action="log_meal",
                extracted=_slots(
                    meal_type="breakfast",
                    foods=[{"name": "包子", "weight_g": 0}, {"name": "鸡蛋", "weight_g": 0}],
                ),
            )
        )
        assert prepared["name"] == "log_meal"
        assert prepared["args"]["meal_type"] == "breakfast"
        names = [item["name"] for item in prepared["args"]["foods"]]
        assert names == ["包子", "鸡蛋"]
        assert all(item["weight_g"] > 0 for item in prepared["args"]["foods"])
    finally:
        db.close()
        engine.dispose()


def test_meal_weight_filler_is_not_food_and_llm_fills() -> None:
    """记餐槽位里的语气词不能当食材；合法菜名和克重仍进确认卡。"""
    from app.agents.writes.extract import clean_food_name

    assert clean_food_name("然后大概") == ""
    assert clean_food_name("约") == ""
    assert clean_food_name("新疆炒米粉约") == "新疆炒米粉"
    assert clean_food_name("一碗米饭") == "米饭"
    assert clean_food_name("三文鱼") == "三文鱼"
    engine, db = _db()
    try:
        user = User(username="write_meal_weight", password_hash="x")
        db.add(user)
        db.flush()
        prepared = asyncio.run(
            prepare_write(
                intent="meals",
                text="加肉、加蛋了，然后大概500g吧",
                tools=build_assistant_tools(db, user.id),
                user_id=user.id,
                forced_action="log_meal",
                extracted=_slots(
                    foods=[
                        {"name": "新疆炒米粉", "weight_g": 500},
                        {"name": "然后大概", "weight_g": 100},
                    ]
                ),
            )
        )
        assert prepared["name"] == "log_meal"
        assert prepared["args"]["foods"] == [{"name": "新疆炒米粉", "weight_g": 500.0}]
    finally:
        db.close()
        engine.dispose()


def test_prepare_add_followup_with_payload_and_forced_action() -> None:
    # 回归：补答句「1个，明天到期」本身无动词，靠 guarded 动作与 payload 补全字段。
    engine, db = _db()
    try:
        user = User(username="write_followup", password_hash="x")
        db.add(user)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        prepared = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="1个，明天到期",
                tools=tools,
                user_id=user.id,
                forced_action="add_fridge_item",
                extracted=_slots(name="蛋糕", quantity="1个", expiry_date="明天"),
            )
        )
        assert prepared["name"] == "add_fridge_item"
        assert prepared["args"]["name"] == "蛋糕"
        assert prepared["args"]["quantity"] == "1"
        assert prepared["args"]["expiry_date"] == (date.today() + timedelta(days=1)).isoformat()
        assert not prepared.get("ask")
    finally:
        db.close()
        engine.dispose()


def test_profile_relative_weight_card_and_claim_guard() -> None:
    from app.infra.tables import UserProfile
    from app.agents.kernel.result import claimed_write_without_commit

    engine, db = _db()
    try:
        user = User(username="profile_rel", password_hash="x")
        db.add(user)
        db.flush()
        db.add(
            UserProfile(
                user_id=user.id,
                weight_kg=57.0,
                height_cm=165.0,
                age=28,
                gender="female",
                activity_level="light",
                goal="balanced",
            )
        )
        db.flush()
        assert relative_weight_kg("我现在胖了两斤") == 1.0
        assert relative_weight_kg("瘦了1公斤") == -1.0
        tools = build_assistant_tools(db, user.id)
        prepared = asyncio.run(
            prepare_write(
                intent="profile",
                text="我现在胖了两斤",
                tools=tools,
                user_id=user.id,
                forced_action="patch_profile",
                extracted=_slots(),
            )
        )
        assert prepared["name"] == "patch_profile"
        assert prepared["args"] == {"weight_kg": 58.0}
        # 模型自报「已为您提交体重修改」但没有写工具结果时必须被拦截。
        assert claimed_write_without_commit(
            "已为您提交体重修改，您的档案体重已从 57.0 kg 更新为 58.0 kg。", []
        )
    finally:
        db.close()
        engine.dispose()


def test_fridge_quantity_and_catalog_category() -> None:
    assert fridge_quantity("1 份") == "1"
    assert fridge_quantity("2个") == "2"
    assert fridge_quantity("") == "1"
    assert catalog_fridge_category("鸡蛋") == "肉蛋"
    assert catalog_fridge_category("牛奶") == "豆奶"
    assert catalog_fridge_category("西红柿") == "蔬果"


def test_understand_slots_drive_profile_weight() -> None:
    from app.agents.understanding.resolver import resolve_turn

    decision = resolve_turn("体重改成 62")
    assert decision.write_action == "patch_profile"
    assert decision.slots["weight_kg"] == 62
    assert not resolve_turn("冰箱里有什么临期的").write_action


def test_load_fridge_facts_without_model() -> None:
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.agents.skills.prefetch import load_intent_facts

    engine, db = _db()
    try:
        user = User(username="load_u", password_hash="x")
        db.add(user)
        db.flush()
        db.add(FridgeItem(user_id=user.id, name="黄瓜", quantity="2 根", category="蔬果"))
        db.flush()
        tools = build_assistant_tools(db, user.id)
        out = asyncio.run(
            load_intent_facts(
                "fridge_status",
                {"messages": [HumanMessage(content="冰箱里有牛奶吗")]},
                tools,
            )
        )
        fact = next(msg.content for msg in out["messages"] if isinstance(msg, SystemMessage))
        assert "黄瓜" in fact
        assert "牛奶" not in fact
    finally:
        db.close()
        engine.dispose()


def test_buffer_drops_prewrite_text_before_card(monkeypatch) -> None:
    """模型先输出“好的我帮你删”再调 guarded 写工具时，缓冲必须整轮丢弃，前端只收到确认卡。"""
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langgraph.checkpoint.memory import InMemorySaver

    class LeakModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "leak-model"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="好的，我这就帮你把西红柿删掉。",
                            tool_calls=[
                                {
                                    "name": "delete_fridge_item",
                                    "args": {},
                                    "id": "w1",
                                    "type": "tool_call",
                                }
                            ],
                        )
                    )
                ]
            )

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: LeakModel())
    engine, db = _db()
    try:
        user = User(username="leak_u", password_hash="x")
        db.add(user)
        db.flush()
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="2 个", category="蔬果")
        db.add(tomato)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        saver = InMemorySaver()

        async def collect():
            events = []
            async for kind, data in stream_assistant(
                user_id=user.id,
                session_id="leak-1",
                packed_messages=[{"role": "user", "content": "帮我把西红柿删了"}],
                tools=tools,
                checkpointer=saver,
                thread_id=f"{user.id}:leak-1",
            ):
                events.append((kind, data))
            return events

        events = asyncio.run(collect())
        assert [kind for kind, _ in events] == ["interrupt"]
        assert events[0][1]["action_requests"][0]["name"] == "delete_fridge_item"
    finally:
        db.close()
        engine.dispose()


def test_buffer_write_turn_for_colloquial_delete() -> None:
    import app.agents.kernel.runtime as runtime

    assert not hasattr(runtime, "should_hide_write_stream")
    # hide_write_stream 已改名迁入 kernel.streams：读 decision 判定缓冲，不重算意图。
    assert not hasattr(runtime, "hide_write_stream")
    decision = {"intent": "fridge_status", "write_action": "delete_fridge_item"}
    assert buffer_write_turn(decision, "帮我把西红柿删了")
    assert buffer_write_turn({"intent": "fridge_status", "write_action": "add_fridge_item"}, "1个西红柿加回去")
    assert not buffer_write_turn({"intent": "fridge_status", "write_action": ""}, "冰箱里有什么临期的")
    assert not buffer_write_turn({"intent": "fridge_status"}, "冰箱里有牛奶吗")
    assert buffer_write_turn({"intent": "guide", "write_hint": "delete_meal"}, "随便说说")
    assert not buffer_write_turn(None, "帮我把西红柿删了")


def test_claimed_write_guard_requires_committed_marker() -> None:
    import json

    from langchain_core.messages import AIMessage, ToolMessage

    from app.agents.kernel.result import claimed_write_without_commit

    cancel_tool = ToolMessage(
        content=json.dumps(
            {"committed": False, "name": "delete_fridge_item", "message": "已取消这项修改。"},
            ensure_ascii=False,
        ),
        name="delete_fridge_item",
        tool_call_id="1",
    )
    # 取消确认也会留下同名 ToolMessage，但没有 committed 标记，守卫必须拦住模型的“已删除”文案
    assert claimed_write_without_commit(
        "已帮你删除这件食材，冰箱里现在空了。", [AIMessage(content=""), cancel_tool]
    )
    ok_tool = ToolMessage(
        content=json.dumps(
            {"committed": True, "name": "delete_fridge_item", "result": {"success": True}},
            ensure_ascii=False,
        ),
        name="delete_fridge_item",
        tool_call_id="2",
    )
    assert not claimed_write_without_commit("已帮你删除这件食材。", [ok_tool])
    memory_tool = ToolMessage(
        content=json.dumps({"ok": True, "action": "add", "message": "已记住：不吃葱"}, ensure_ascii=False),
        name="manage_memory",
        tool_call_id="3",
    )
    assert not claimed_write_without_commit("已记住你不吃葱。", [memory_tool])


def test_invoke_guarded_write_passes_committed_json(monkeypatch) -> None:
    import json

    from app.agents.writes import flow as write_flow

    async def fake_commit(state, tools):
        return write_flow._done("delete_meal", {"success": True, "meal_id": 5}, "已按确认删除这餐。")

    async def fake_cancel(state, tools):
        return write_flow._halt("已取消这项修改。")

    monkeypatch.setattr("app.agents.writes.flow.run_write", fake_commit)
    data = json.loads(asyncio.run(write_flow.invoke_guarded_write("delete_meal", {"user_id": 1}, [])))
    assert data["committed"] is True
    assert data["name"] == "delete_meal"
    monkeypatch.setattr("app.agents.writes.flow.run_write", fake_cancel)
    data = json.loads(asyncio.run(write_flow.invoke_guarded_write("delete_meal", {"user_id": 1}, [])))
    assert data["committed"] is False
    assert "已取消" in data["message"]


def test_nutrition_and_kitchen_load_return_facts_only(monkeypatch) -> None:
    from langchain_core.messages import HumanMessage, SystemMessage

    from app.agents.skills.prefetch import load_intent_facts

    monkeypatch.setattr("app.modules.nutrition.service.search", lambda *a, **k: [])
    monkeypatch.setattr("app.modules.kitchen.recipe_flow.search", lambda *a, **k: [])
    monkeypatch.setattr("app.tools.kitchen.guide_text", lambda *a, **k: "少油少盐")
    engine, db = _db()
    try:
        user = User(username="load_nk", password_hash="x")
        db.add(user)
        db.flush()
        db.add(FridgeItem(user_id=user.id, name="黄瓜", quantity="2 根", category="蔬果"))
        db.flush()
        tools = build_assistant_tools(db, user.id)
        nutrition = asyncio.run(
            load_intent_facts(
                "nutrition",
                {"messages": [HumanMessage(content="今天营养怎么样")]},
                tools,
            )
        )
        nutrition_fact = next(msg.content for msg in nutrition["messages"] if isinstance(msg, SystemMessage))
        assert "nutrition_summary" in nutrition_fact
        assert '"advice"' not in nutrition_fact

        kitchen = asyncio.run(
            load_intent_facts(
                "kitchen",
                {"messages": [HumanMessage(content="今晚吃什么")]},
                tools,
            )
        )
        kitchen_fact = next(msg.content for msg in kitchen["messages"] if isinstance(msg, SystemMessage))
        assert "黄瓜" in kitchen_fact
        assert '"recipes"' not in kitchen_fact
        assert '"text"' not in kitchen_fact
    finally:
        db.close()
        engine.dispose()


def test_stream_write_interrupt_has_no_delta(monkeypatch) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    from tests.fake_chat import ScriptedChatModel

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: ScriptedChatModel())

    engine, db = _db()
    try:
        user = User(username="stream_u", password_hash="x")
        db.add(user)
        db.flush()
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="2 个", category="蔬果")
        db.add(tomato)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        saver = InMemorySaver()

        async def collect(message: str, session_id: str):
            events = []
            async for kind, data in stream_assistant(
                user_id=user.id,
                session_id=session_id,
                packed_messages=[{"role": "user", "content": message}],
                tools=tools,
                checkpointer=saver,
                thread_id=f"{user.id}:{session_id}",
            ):
                events.append((kind, data))
            return events

        write_events = asyncio.run(collect("帮我把西红柿删了", "stream-s1"))
        assert [kind for kind, _ in write_events] == ["interrupt"]
        assert write_events[0][1]["action_requests"][0]["name"] == "delete_fridge_item"
        assert write_events[0][1]["action_requests"][0]["args"]["item_id"] == tomato.id

        ask_events = asyncio.run(collect("帮我把冰箱里的榴莲删了", "stream-s2"))
        assert [kind for kind, _ in ask_events] == ["delta", "result"]
        assert "没有找到要删的食材" in str(ask_events[0][1])
    finally:
        db.close()
        engine.dispose()


def _expired_fridge(db, user_id: int):
    yesterday = date.today() - timedelta(days=1)
    avocado = FridgeItem(
        user_id=user_id, name="牛油果", quantity="半个", category="蔬果", expiry_date=yesterday
    )
    corn = FridgeItem(user_id=user_id, name="玉米", quantity="1根", category="谷薯", expiry_date=yesterday)
    salmon = FridgeItem(
        user_id=user_id,
        name="三文鱼",
        quantity="2条",
        category="肉蛋",
        expiry_date=date.today() + timedelta(days=30),
    )
    db.add_all([avocado, corn, salmon])
    db.flush()
    return avocado, corn, salmon


def test_pronoun_delete_unique_expired_makes_card() -> None:
    engine, db = _db()
    try:
        user = User(username="pronoun_u", password_hash="x")
        db.add(user)
        db.flush()
        cake = FridgeItem(
            user_id=user.id,
            name="蛋糕",
            quantity="1",
            category="其他",
            expiry_date=date.today() - timedelta(days=1),
        )
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="2 个", category="蔬果")
        db.add_all([cake, tomato])
        db.flush()
        tools = build_assistant_tools(db, user.id)
        prepared = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="那给他删了吧",
                tools=tools,
                user_id=user.id,
                forced_action="delete_fridge_item",
                extracted=_slots(name="蛋糕"),
            )
        )
        assert prepared["name"] == "delete_fridge_item"
        assert prepared["interrupt"]["action_requests"][0]["args"]["item_id"] == cake.id
    finally:
        db.close()
        engine.dispose()


def test_delete_two_expired_items_makes_two_cards() -> None:
    engine, db = _db()
    try:
        user = User(username="expired_u", password_hash="x")
        db.add(user)
        db.flush()
        avocado, corn, salmon = _expired_fridge(db, user.id)
        tools = build_assistant_tools(db, user.id)
        prepared = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="帮我把那两个过期的删了",
                tools=tools,
                user_id=user.id,
                forced_action="delete_fridge_item",
                extracted=_slots(state="expired", count=2),
            )
        )
        ids = {req["args"]["item_id"] for req in prepared["interrupt"]["action_requests"]}
        assert prepared["name"] == "delete_fridge_item"
        assert ids == {avocado.id, corn.id}
        assert salmon.id not in ids
    finally:
        db.close()
        engine.dispose()


def test_delete_expired_count_mismatch_asks() -> None:
    engine, db = _db()
    try:
        user = User(username="expired_one", password_hash="x")
        db.add(user)
        db.flush()
        db.add(
            FridgeItem(
                user_id=user.id,
                name="牛油果",
                quantity="半个",
                category="蔬果",
                expiry_date=date.today() - timedelta(days=1),
            )
        )
        db.flush()
        prepared = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="帮我把那两个过期的删了",
                tools=build_assistant_tools(db, user.id),
                user_id=user.id,
                forced_action="delete_fridge_item",
                extracted=_slots(state="expired", count=2),
            )
        )
        assert "2 件" in prepared["ask"]
        assert "牛油果" in prepared["ask"]
        assert prepared["draft"]["action"] == "delete_fridge_item"
    finally:
        db.close()
        engine.dispose()


def test_approve_deletes_only_expired_items(monkeypatch) -> None:
    engine, db = _db()
    try:
        user = User(username="expired_ok", password_hash="x")
        db.add(user)
        db.flush()
        _expired_fridge(db, user.id)
        tools = build_assistant_tools(db, user.id)

        def fake_interrupt(payload):
            return {"decisions": [{"type": "approve"} for _ in payload["action_requests"]]}

        monkeypatch.setattr("app.agents.writes.flow.interrupt", fake_interrupt)
        out = asyncio.run(
            run_write(
                _write_state(
                    user.id,
                    "expired-ok",
                    "帮我把那两个过期的删了",
                    "delete_fridge_item",
                    state="expired",
                    count=2,
                ),
                tools,
            )
        )
        left = [
            row.name
            for row in db.scalars(
                select(FridgeItem).where(FridgeItem.user_id == user.id, FridgeItem.is_deleted.is_(False))
            )
        ]
        assert "已按确认" in out["messages"][-1].content
        assert left == ["三文鱼"]
    finally:
        db.close()
        engine.dispose()


def test_delete_followup_reopens_expired_card(monkeypatch) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    from tests.fake_chat import ScriptedChatModel

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: ScriptedChatModel())

    engine, db = _db()
    try:
        user = User(username="expired_follow", password_hash="x")
        db.add(user)
        db.flush()
        avocado, corn, _salmon = _expired_fridge(db, user.id)
        remember_write_draft(
            user.id,
            "expired-follow",
            {"action": "delete_fridge_item", "item_ids": [avocado.id, corn.id]},
        )
        tools = build_assistant_tools(db, user.id)
        saver = InMemorySaver()

        async def collect():
            events = []
            async for kind, data in stream_assistant(
                user_id=user.id,
                session_id="expired-follow",
                packed_messages=[
                    {"role": "user", "content": "帮我把那两个过期的删了"},
                    {"role": "assistant", "content": "请确认要删的食材。"},
                    {"role": "user", "content": "删除"},
                ],
                tools=tools,
                active_workflow="fridge_status",
                checkpointer=saver,
                thread_id=f"{user.id}:expired-follow",
            ):
                events.append((kind, data))
            return events

        events = asyncio.run(collect())
        assert [kind for kind, _ in events] == ["interrupt"]
        ids = {req["args"]["item_id"] for req in events[0][1]["action_requests"]}
        assert ids == {avocado.id, corn.id}
    finally:
        db.close()
        engine.dispose()


def test_fridge_delete_ask_does_not_become_meal_draft() -> None:
    # 本用例验证追问形状与草稿类型，不依赖线上/本地抽取模型输出
    engine, db = _db()
    try:
        user = User(username="expired_draft", password_hash="x")
        db.add(user)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        out = asyncio.run(
            run_write(
                _write_state(user.id, "expired-draft", "帮我把冰箱里的榴莲删了", "delete_fridge_item", name="榴莲"),
                tools,
            )
        )
        draft = last_write_draft(user.id, "expired-draft")
        assert "没有找到要删的食材" in out["messages"][0].content
        assert draft and draft.get("action") == "delete_fridge_item"
    finally:
        db.close()
        engine.dispose()


def test_single_agent_graph_approve_commits(monkeypatch) -> None:
    """新图端到端：模型调 guarded 写工具 → interrupt → resume approve → 真落库。"""
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agents.kernel.runtime import resume_assistant
    from tests.fake_chat import ScriptedChatModel

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: ScriptedChatModel())
    engine, db = _db()
    try:
        user = User(username="graph_approve", password_hash="x")
        db.add(user)
        db.flush()
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="1个", category="蔬果")
        db.add(tomato)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        saver = InMemorySaver()
        thread = f"{user.id}:graph-approve"

        async def collect():
            events = []
            async for kind, data in stream_assistant(
                user_id=user.id,
                session_id="graph-approve",
                packed_messages=[{"role": "user", "content": "帮我把西红柿删了"}],
                tools=tools,
                checkpointer=saver,
                thread_id=thread,
            ):
                events.append((kind, data))
            return events

        events = asyncio.run(collect())
        assert [kind for kind, _ in events] == ["interrupt"]
        assert events[0][1]["action_requests"][0]["name"] == "delete_fridge_item"

        out = asyncio.run(
            resume_assistant(
                user_id=user.id,
                session_id="graph-approve",
                decisions=[{"type": "approve"}],
                tools=tools,
                previous_workflow="fridge_status",
                checkpointer=saver,
                thread_id=thread,
            )
        )
        assert out["answer"] == "修改已经按确认结果记上了。"
        assert "已按确认完成这项修改" not in out["answer"]
        db.expire_all()
        left = [
            row.name
            for row in db.scalars(
                select(FridgeItem).where(
                    FridgeItem.user_id == user.id, FridgeItem.is_deleted.is_(False)
                )
            )
        ]
        assert "西红柿" not in left
    finally:
        db.close()
        engine.dispose()


def test_cancel_claim_is_replaced_by_guard_on_graph(monkeypatch) -> None:
    """必测项：取消确认后模型仍说「已删除」，守卫必须替换文案并写账本镜像。"""
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage, ToolMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agents.kernel.runtime import resume_assistant

    class ClaimModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "claim-model"

        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
            last_tool = next((m for m in reversed(messages) if isinstance(m, ToolMessage)), None)
            if last_tool is not None:
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content="已帮你删除西红柿。"))]
                )
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "name": "delete_fridge_item",
                                    "args": {},
                                    "id": "w1",
                                    "type": "tool_call",
                                }
                            ],
                        )
                    )
                ]
            )

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: ClaimModel())
    engine, db = _db()
    try:
        user = User(username="graph_cancel", password_hash="x")
        db.add(user)
        db.flush()
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="1个", category="蔬果")
        db.add(tomato)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        saver = InMemorySaver()
        thread = f"{user.id}:graph-cancel"

        async def collect():
            events = []
            async for kind, data in stream_assistant(
                user_id=user.id,
                session_id="graph-cancel",
                packed_messages=[{"role": "user", "content": "帮我把西红柿删了"}],
                tools=tools,
                checkpointer=saver,
                thread_id=thread,
            ):
                events.append((kind, data))
            return events

        events = asyncio.run(collect())
        assert [kind for kind, _ in events] == ["interrupt"]

        out = asyncio.run(
            resume_assistant(
                user_id=user.id,
                session_id="graph-cancel",
                decisions=[{"type": "reject"}],
                tools=tools,
                previous_workflow="fridge_status",
                checkpointer=saver,
                thread_id=thread,
            )
        )
        assert "已取消这项修改" in out["answer"]
        db.expire_all()
        left = [
            row.name
            for row in db.scalars(
                select(FridgeItem).where(
                    FridgeItem.user_id == user.id, FridgeItem.is_deleted.is_(False)
                )
            )
        ]
        assert "西红柿" in left
        guard = out["meta"]["decision"]["guard"]
        assert guard["claimed_without_commit"] is False
        commit = out["meta"]["decision"]["commit"]
        assert commit["decision"] == "reject"
    finally:
        db.close()
        engine.dispose()


def test_write_payload_does_not_override_delete_count(monkeypatch) -> None:
    """回归：模型给的 payload 常带库存数量（如「2个」），不得污染删除件数解析导致不弹卡。"""
    engine, db = _db()
    try:
        user = User(username="payload_del", password_hash="x")
        db.add(user)
        db.flush()
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="2个", category="蔬果")
        db.add(tomato)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        captured: dict = {}

        def fake_interrupt(payload):
            captured["payload"] = payload
            return {"decisions": [{"type": "reject"}]}

        monkeypatch.setattr("app.agents.writes.flow.interrupt", fake_interrupt)
        asyncio.run(
            run_write(
                {
                    **_write_state(user.id, "payload-del", "帮我把西红柿删了", "delete_fridge_item", name="西红柿"),
                    "write_payload": "删除西红柿（id=1，2个，冷藏）",
                },
                tools,
            )
        )
        req = captured["payload"]["action_requests"][0]
        assert req["name"] == "delete_fridge_item"
        assert req["args"]["item_id"] == tomato.id
    finally:
        db.close()
        engine.dispose()


def test_write_interrupt_publishes_ledger_with_card_keys(monkeypatch) -> None:
    """§11：确认卡中断路径也发布账本（日志/Langfuse），card 默认只记 keys 不记参数值。"""
    from langgraph.checkpoint.memory import InMemorySaver

    from tests.fake_chat import ScriptedChatModel

    published: list[dict] = []
    monkeypatch.setattr(
        "app.agents.kernel.runtime.publish_ledger", lambda led: published.append(led)
    )
    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: ScriptedChatModel())
    engine, db = _db()
    try:
        user = User(username="obs_card", password_hash="x")
        db.add(user)
        db.flush()
        db.add(FridgeItem(user_id=user.id, name="西红柿", quantity="2个", category="蔬果"))
        db.flush()
        tools = build_assistant_tools(db, user.id)
        saver = InMemorySaver()

        async def collect():
            events = []
            async for kind, data in stream_assistant(
                user_id=user.id,
                session_id="obs-card",
                packed_messages=[{"role": "user", "content": "帮我把西红柿删了"}],
                tools=tools,
                checkpointer=saver,
                thread_id=f"{user.id}:obs-card",
            ):
                events.append((kind, data))
            return events

        events = asyncio.run(collect())
        assert [kind for kind, _ in events] == ["interrupt"]
        assert published, "interrupt 路径应发布账本"
        led = published[-1]
        assert led["intent"]["value"] == "fridge_status"
        card = led["card"]
        assert card["name"] == "delete_fridge_item"
        assert card["rows"] >= 1
        assert card["keys"] == ["item_id"]
        assert "values" not in card
    finally:
        db.close()
        engine.dispose()


def test_add_back_and_pronoun_and_query_graph(monkeypatch) -> None:
    """验收：加回去出添加卡；代词删除出卡；查询不误写。"""
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agents.kernel.runtime import resume_assistant
    from tests.fake_chat import ScriptedChatModel

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: ScriptedChatModel())
    engine, db = _db()
    try:
        user = User(username="replay_u", password_hash="x")
        db.add(user)
        db.flush()
        tomato = FridgeItem(user_id=user.id, name="西红柿", quantity="1个", category="蔬果")
        db.add(tomato)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        saver = InMemorySaver()

        async def collect(message: str, session_id: str, packed=None):
            events = []
            async for kind, data in stream_assistant(
                user_id=user.id,
                session_id=session_id,
                packed_messages=packed or [{"role": "user", "content": message}],
                tools=tools,
                checkpointer=saver,
                thread_id=f"{user.id}:{session_id}",
            ):
                events.append((kind, data))
            return events

        query_events = asyncio.run(collect("冰箱里有什么临期的", "replay-query"))
        assert "interrupt" not in [kind for kind, _ in query_events]

        delete_events = asyncio.run(collect("帮我把西红柿删了", "replay-del"))
        assert [kind for kind, _ in delete_events] == ["interrupt"]
        asyncio.run(
            resume_assistant(
                user_id=user.id,
                session_id="replay-del",
                decisions=[{"type": "approve"}],
                tools=tools,
                previous_workflow="fridge_status",
                checkpointer=saver,
                thread_id=f"{user.id}:replay-del",
            )
        )

        add_events = asyncio.run(
            collect(
                "1个西红柿加回去",
                "replay-add",
                packed=[
                    {"role": "user", "content": "帮我把西红柿删了"},
                    {"role": "assistant", "content": "已按确认从冰箱移除这件食材。"},
                    {"role": "user", "content": "1个西红柿加回去"},
                ],
            )
        )
        assert [kind for kind, _ in add_events] == ["interrupt"]
        card = add_events[0][1]["action_requests"][0]
        assert card["name"] == "add_fridge_item"
        assert card["args"]["name"] == "西红柿"
        assert card["args"]["quantity"] == "1"

        also_add = asyncio.run(collect("把1个西红柿加回去", "replay-add2"))
        assert also_add[0][1]["action_requests"][0]["args"]["name"] == "西红柿"
        assert also_add[0][1]["action_requests"][0]["args"]["quantity"] == "1"

        # 重新放入西红柿，验证代词删除读理解槽位而不是当前句关键词。
        db.add(FridgeItem(user_id=user.id, name="西红柿", quantity="1个", category="蔬果"))
        db.flush()
        pronoun = asyncio.run(
            collect(
                "把他删了",
                "replay-pronoun",
                packed=[
                    {"role": "user", "content": "帮我把西红柿删了"},
                    {"role": "assistant", "content": "已取消这项修改。"},
                    {"role": "user", "content": "把他删了"},
                ],
            )
        )
        assert [kind for kind, _ in pronoun] == ["interrupt"]
        assert pronoun[0][1]["action_requests"][0]["name"] == "delete_fridge_item"
    finally:
        db.close()
        engine.dispose()


def test_understand_failed_is_fixed_and_query_is_not(monkeypatch) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agents.kernel.runtime import run_assistant
    from app.agents.safety.responses import UNDERSTAND_FAILED_TEXT
    from tests.fake_chat import ScriptedChatModel

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: ScriptedChatModel())
    engine, db = _db()
    try:
        user = User(username="understand_fail", password_hash="x")
        db.add(user)
        db.flush()
        tools = build_assistant_tools(db, user.id)

        def boom(*_a, **_k):
            raise RuntimeError("understand down")

        monkeypatch.setattr("app.agents.understanding.resolver.understand_turn", boom)
        failed = asyncio.run(
            run_assistant(
                user_id=user.id,
                session_id="uf-1",
                packed_messages=[{"role": "user", "content": "1个西红柿加回去"}],
                tools=tools,
                checkpointer=InMemorySaver(),
                thread_id=f"{user.id}:uf-1",
            )
        )
        assert failed["answer"] == UNDERSTAND_FAILED_TEXT

        monkeypatch.setattr(
            "app.agents.understanding.resolver.understand_turn",
            lambda text, **k: __import__("tests.conftest", fromlist=["understand_fixture"]).understand_fixture(
                text, intent="fridge_status"
            ),
        )
        query = asyncio.run(
            run_assistant(
                user_id=user.id,
                session_id="uf-2",
                packed_messages=[{"role": "user", "content": "冰箱里有什么临期的"}],
                tools=tools,
                checkpointer=InMemorySaver(),
                thread_id=f"{user.id}:uf-2",
            )
        )
        assert query["answer"] != UNDERSTAND_FAILED_TEXT
        assert "interrupt" not in str(query)
    finally:
        db.close()
        engine.dispose()


def test_specialist_tools_drop_write_when_not_allowed() -> None:
    from app.agents.skills.registry import tools_for

    engine, db = _db()
    try:
        user = User(username="tools_u", password_hash="x")
        db.add(user)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        names = {tool.name for tool in tools_for("fridge_status", tools, allow_write=False)}
        assert "fridge_list" in names
        assert "add_fridge_item" not in names
        assert "delete_fridge_item" not in names
    finally:
        db.close()
        engine.dispose()
