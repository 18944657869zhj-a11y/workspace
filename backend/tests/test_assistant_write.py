"""写入固定节点：查真实对象、确认后落库。不打真实模型。"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.kernel.streams import buffer_write_turn
from app.agents.kernel.runtime import stream_assistant
from app.agents.writes.policy import decide_cache_key, is_query_turn, is_write_turn
from app.agents.writes.extract import (
    catalog_fridge_category,
    fridge_add_name,
    fridge_quantity,
    fill_meal_weights,
    foods_from_meal_text,
    match_fridge_item,
    match_meal,
    relative_weight_kg,
    rule_extract,
)
from app.agents.writes.flow import (
    last_write_draft,
    prepare_write,
    remember_write_draft,
    run_write,
)
from app.infra.cache import cache_set
from app.infra.db import Base
from app.infra import tables  # noqa: F401
from app.infra.tables import FridgeItem, Meal, MealItem, User
from langchain_core.messages import HumanMessage
from app.tools.assistant import build_assistant_tools


def _db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    return engine, session


def test_write_turn_separates_query_and_write() -> None:
    assert is_write_turn("fridge_status", "帮我删除这个胡萝卜")
    assert is_write_turn("fridge_status", "帮我把西红柿删了")
    assert is_write_turn("fridge_status", "把西红柿丢掉")
    assert is_write_turn("fridge_status", "把黄瓜的到期日改成明天")
    assert is_write_turn("fridge_status", "给我加一份胡萝卜")
    assert is_write_turn("fridge_status", "帮我加个西红柿")
    assert is_write_turn("fridge_status", "帮我把这个物品加进去")
    assert not is_write_turn("fridge_status", "冰箱里有什么临期的")
    assert not is_write_turn("fridge_status", "冰箱里有牛奶吗")
    assert is_query_turn("冰箱里有什么临期的？")
    assert is_query_turn("冰箱里有牛奶吗")
    assert not is_query_turn("加个鸡蛋吧")
    assert not is_query_turn("买了盒牛奶放到冰箱")
    assert is_write_turn("meals", "记午餐 番茄炒蛋 200克")
    assert is_write_turn("meals", "帮我记录一下早餐")
    assert is_write_turn("meals", "早餐吃了一个包子，两个鸡蛋")
    assert is_write_turn("meals", "删除昨天的午餐")
    assert is_write_turn("meals", "复刻昨天的午餐")
    assert not is_write_turn("meals", "今天吃了多少")
    assert is_write_turn("meals", "我没看到你记录了呀")
    assert is_query_turn("今天吃了多少")
    assert not is_query_turn("我不知道多少克")
    assert is_write_turn("profile", "把体重改成61")
    assert not is_write_turn("profile", "我的体重是多少")
    assert is_write_turn("meal_plan", "帮我生成今天的膳食方案")
    assert is_write_turn("meal_plan", "换一餐午餐")
    assert not is_write_turn("meal_plan", "看看我的膳食方案")
    assert is_write_turn("nutrition", "保存营养周报")
    assert not is_write_turn("nutrition", "今天营养怎么样")


def test_match_fridge_uses_live_name_not_seq() -> None:
    items = [
        {"id": 26, "name": "西红柿", "seq": 1},
        {"id": 29, "name": "胡萝卜", "seq": 2},
    ]
    hit = match_fridge_item(items, "帮我删除这个胡萝卜")
    assert hit and hit["id"] == 29
    assert match_fridge_item(items, "冰箱里有什么") is None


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
            )
        )
        assert egg["args"]["name"] == "鸡蛋"
        assert egg["args"]["quantity"] == "1"
        assert egg["args"]["category"] == "肉蛋"
        milk = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="冰箱里有牛奶吗\n帮我把这个物品加进去",
                tools=tools,
                user_id=user.id,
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
            )
        )
        assert missing.get("ask")
        assert "食材名称" in missing["ask"]
        cache_set(
            decide_cache_key(user.id, "买了盒牛奶放到冰箱"),
            {"write": True, "action": "add_fridge_item", "name": "牛奶"},
            ttl_sec=60,
        )
        milk_buy = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text="买了盒牛奶放到冰箱",
                tools=tools,
                user_id=user.id,
                cache_text="买了盒牛奶放到冰箱",
            )
        )
        assert milk_buy["args"]["name"] == "牛奶"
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
                {
                    "user_id": user.id,
                    "session_id": "s1",
                    "intent": "fridge_status",
                    "messages": [HumanMessage(content="帮我删除这个胡萝卜")],
                },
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
                {
                    "user_id": user.id,
                    "session_id": "s2",
                    "intent": "meals",
                    "messages": [HumanMessage(content="删除昨天的午餐")],
                },
                tools,
            )
        )
        assert "已取消" in out["messages"][0].content
        assert db.get(Meal, meal.id).is_deleted is False
    finally:
        db.close()
        engine.dispose()


def test_meal_foods_use_catalog_portion_and_keep_followup() -> None:
    foods = foods_from_meal_text("帮我记录一下早餐\n早餐吃了一个包子，两个鸡蛋\n肉包")
    assert {item["name"] for item in foods} == {"肉包", "鸡蛋"}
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


def test_meal_weight_filler_is_not_food_and_llm_fills(monkeypatch) -> None:
    """回归：「然后大概500g」「约500g」不能被规则拆成食材，且要放行给 LLM 补抽取。"""
    from app.agents.writes.extract import clean_food_name, needs_llm

    text = "加肉、加蛋了，然后大概500g吧\n约500g"
    assert clean_food_name("然后大概") == ""
    assert clean_food_name("约") == ""
    assert clean_food_name("新疆炒米粉约") == "新疆炒米粉"
    assert clean_food_name("一碗米饭") == "米饭"
    assert clean_food_name("三文鱼") == "三文鱼"
    # 有克重但菜名全是语气词：规则返回空，触发 LLM 补抽取
    assert foods_from_meal_text(text) == []
    extracted = rule_extract("meals", text, forced_action="log_meal")
    assert extracted["foods"] == []
    assert needs_llm("meals", extracted, text) is True
    # 正常菜名+克重仍走规则，且量词/约会被清洗
    assert foods_from_meal_text("鸡胸肉200g，一碗米饭150g") == [
        {"name": "鸡胸肉", "weight_g": 200.0},
        {"name": "米饭", "weight_g": 150.0},
    ]

    async def fake_llm(intent, text, catalog):
        return {
            "foods": [
                {"name": "新疆炒米粉", "weight_g": 500},
                {"name": "然后大概", "weight_g": 100},
            ]
        }

    monkeypatch.setattr("app.agents.writes.prepare.llm_extract", fake_llm)
    engine, db = _db()
    try:
        user = User(username="write_meal_weight", password_hash="x")
        db.add(user)
        db.flush()
        prepared = asyncio.run(
            prepare_write(
                intent="meals",
                text=text,
                tools=build_assistant_tools(db, user.id),
                user_id=user.id,
                forced_action="log_meal",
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
        recent = "蛋糕\n蛋糕啊\n你先加进去\n1个，明天到期"
        payload = "蛋糕，数量1个，到期日期2026-12-23"
        prepared = asyncio.run(
            prepare_write(
                intent="fridge_status",
                text=f"{recent}\n{payload}",
                tools=tools,
                user_id=user.id,
                forced_action="add_fridge_item",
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
    from app.agents.kernel.runtime import claimed_write_without_commit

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


def test_rule_extract_profile_weight() -> None:
    data = rule_extract("profile", "把体重改成61")
    assert data["action"] == "patch_profile"
    assert data["weight_kg"] == 61


def test_rule_extract_leaves_queries_without_write_action() -> None:
    assert not rule_extract("profile", "我的体重是多少")["action"]
    assert not rule_extract("nutrition", "今天营养怎么样")["action"]
    assert not rule_extract("meal_plan", "看看我的膳食方案")["action"]
    assert not rule_extract("meals", "今天吃了多少")["action"]
    assert rule_extract("fridge_status", "帮我把西红柿删了")["action"] == "delete_fridge_item"
    assert rule_extract("fridge_status", "帮我加个西红柿")["name"] == "西红柿"
    assert fridge_add_name("冰箱里有牛奶吗\n帮我把这个物品加进去") == "牛奶"
    assert fridge_add_name("你能添加食材吗") == ""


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
    decision = {"intent": "fridge_status", "write_hint": ""}
    assert buffer_write_turn(decision, "帮我把西红柿删了")
    assert buffer_write_turn(decision, "帮我加个西红柿")
    assert not buffer_write_turn(decision, "冰箱里有什么临期的")
    assert not buffer_write_turn(decision, "冰箱里有牛奶吗")
    # write_hint 非空直接进入缓冲，不再依赖写动作正则
    assert buffer_write_turn({"intent": "guide", "write_hint": "delete_meal"}, "随便说说")
    assert not buffer_write_turn(None, "帮我把西红柿删了")


def test_claimed_write_guard_requires_committed_marker() -> None:
    import json

    from langchain_core.messages import AIMessage, ToolMessage

    from app.agents.kernel.runtime import claimed_write_without_commit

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
            )
        )
        assert "件数" in prepared["ask"]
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
                {
                    "user_id": user.id,
                    "session_id": "expired-ok",
                    "intent": "fridge_status",
                    "messages": [HumanMessage(content="帮我把那两个过期的删了")],
                },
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


def test_fridge_delete_ask_does_not_become_meal_draft(monkeypatch) -> None:
    # 本用例验证追问形状与草稿类型，不依赖线上/本地抽取模型输出
    async def _no_llm_extract(*_a, **_k):
        return {}

    # 抽取已拆到 prepare 与 handlers，全部打桩避免单测依赖模型输出。
    for target in (
        "app.agents.writes.flow.llm_extract",
        "app.agents.writes.prepare.llm_extract",
        "app.agents.writes.handlers.fridge.llm_extract",
    ):
        monkeypatch.setattr(target, _no_llm_extract, raising=False)
    engine, db = _db()
    try:
        user = User(username="expired_draft", password_hash="x")
        db.add(user)
        db.flush()
        tools = build_assistant_tools(db, user.id)
        out = asyncio.run(
            run_write(
                {
                    "user_id": user.id,
                    "session_id": "expired-draft",
                    "intent": "fridge_status",
                    "messages": [HumanMessage(content="帮我把冰箱里的榴莲删了")],
                },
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
        assert out["answer"] == "已按确认完成。"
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
        assert "我还没有执行这项修改" in out["answer"]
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
        assert guard["claimed_without_commit"] is True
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
                    "user_id": user.id,
                    "session_id": "payload-del",
                    "intent": "fridge_status",
                    "messages": [HumanMessage(content="帮我把西红柿删了")],
                    "forced_write_action": "delete_fridge_item",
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
