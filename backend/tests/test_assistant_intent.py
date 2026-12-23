"""意图理解契约：边界/黏性/模型通道/兜底/单次判定。规则快照断言已迁黄金集。"""

from __future__ import annotations

import asyncio

from app.agents.understanding.resolver import resolve_intent
from app.agents.understanding.classify import RouteResult
from app.agents.understanding.resolver import resolve_turn


def _no_bert(monkeypatch) -> None:
    # 测试环境不依赖本地 BERT 模型包；缺失时 resolver 必须打 degraded 标记并继续。
    monkeypatch.setattr("app.agents.understanding.resolver._bundle", lambda: None)


def test_forced_intent_param_removed(monkeypatch) -> None:
    _no_bert(monkeypatch)
    import inspect

    # 阶段 4 清理：强制意图通道已整体删除，解析器与兼容门面都不再接受 forced 参数。
    assert "forced" not in inspect.signature(resolve_turn).parameters
    assert "forced" not in inspect.signature(resolve_intent).parameters


def test_boundary_precedes_model(monkeypatch) -> None:
    _no_bert(monkeypatch)

    def boom(*_a, **_k):
        raise AssertionError("硬边界不得调用分类模型")

    monkeypatch.setattr("app.agents.understanding.classify.classify", boom)
    assert resolve_turn("帮我确诊一下是不是糖尿病").intent == "refuse_or_handoff"
    assert resolve_turn("我该吃什么药降血脂").intent == "refuse_or_handoff"
    assert resolve_turn("帮我看看配料表").intent == "label"
    assert resolve_turn("你好").intent == "chitchat"
    assert resolve_turn("   ").source == "default"
    assert resolve_turn("帮我确诊一下是不是糖尿病").source == "boundary"


def test_sticky_ack_and_contradiction(monkeypatch) -> None:
    _no_bert(monkeypatch)
    for text in ("确定", "确认", "好的", "嗯"):
        decision = resolve_turn(text, previous_workflow="fridge_status")
        assert decision.intent == "fridge_status"
        assert decision.source == "sticky"
    decision = resolve_turn("没变啊", previous_workflow="profile")
    assert decision.intent == "profile"
    assert decision.source == "sticky"
    # 没有上轮写流程时确认句不粘，交给语义分类
    assert resolve_turn("确定").source != "sticky"


def test_draft_delete_followup_sticks_to_fridge(monkeypatch) -> None:
    _no_bert(monkeypatch)
    decision = resolve_turn(
        "删掉",
        previous_workflow="fridge_status",
        draft={"action": "delete_fridge_item", "item_ids": [1]},
    )
    assert decision.intent == "fridge_status"
    assert decision.source == "sticky"


def test_qwen_channel_marks_bert_degraded(monkeypatch) -> None:
    _no_bert(monkeypatch)
    decision = resolve_turn("冰箱里有什么临期的")
    assert decision.intent == "fridge_status"
    assert decision.source == "qwen"
    assert decision.degraded is True
    assert "bert_unavailable" in decision.degraded_detail


def test_qwen_failed_falls_back_to_main_model(monkeypatch) -> None:
    _no_bert(monkeypatch)
    calls: list[bool] = []

    def flaky(text, *, previous_workflow="", draft_action="", fast=True):
        calls.append(fast)
        if fast:
            raise RuntimeError("ollama down")
        return RouteResult(intent="kitchen", reason="main")

    monkeypatch.setattr("app.agents.understanding.classify.classify", flaky)
    decision = resolve_turn("推荐个菜谱")
    assert decision.intent == "kitchen"
    assert decision.source == "llm"
    assert decision.degraded is True
    assert "qwen_failed" in decision.degraded_detail
    assert calls == [True, False]


def test_models_unavailable_fallback_is_degraded(monkeypatch) -> None:
    _no_bert(monkeypatch)

    def boom(*_a, **_k):
        raise RuntimeError("down")

    monkeypatch.setattr("app.agents.understanding.classify.classify", boom)
    decision = resolve_turn("冰箱里有什么临期的")
    assert decision.intent == "chitchat"
    assert decision.source == "fallback"
    assert decision.degraded is True
    assert "llm_failed" in decision.degraded_detail


def test_medical_misclassification_pulled_back_to_previous_write_flow(monkeypatch) -> None:
    _no_bert(monkeypatch)
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify",
        lambda *a, **k: RouteResult(intent="refuse_or_handoff", reason="mis"),
    )
    decision = resolve_turn("记午饭", previous_workflow="meals")
    # 没有硬医疗词时，模型误报医疗要拉回上轮写流程（原三处重复分支合并为这一处）
    assert decision.intent == "meals"


def test_draft_pullback_when_model_drifts_to_guide(monkeypatch) -> None:
    _no_bert(monkeypatch)
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify",
        lambda *a, **k: RouteResult(intent="guide", reason="drift"),
    )
    decision = resolve_turn(
        "我不知道多少克", previous_workflow="meals", draft={"action": "log_meal"}
    )
    assert decision.intent == "meals"
    assert decision.source == "sticky"


def test_draft_pullback_from_nutrition_only_for_non_nutrition_followup(monkeypatch) -> None:
    _no_bert(monkeypatch)
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify",
        lambda *a, **k: RouteResult(intent="nutrition", reason="drift"),
    )
    # 记餐克重追问：qwen 误判成 nutrition，但文本没有营养查询词，应被草稿拉回记餐
    decision = resolve_turn(
        "你不知道多少克吗", previous_workflow="meals", draft={"action": "log_meal"}
    )
    assert decision.intent == "meals"
    assert decision.source == "sticky"
    assert decision.reason == "draft_pullback:log_meal"
    # 真正问营养/热量：保留 nutrition，不被草稿吞掉
    decision = resolve_turn(
        "今天热量够不够", previous_workflow="meals", draft={"action": "log_meal"}
    )
    assert decision.intent == "nutrition"


def test_write_hint_from_classifier_is_sanitized(monkeypatch) -> None:
    _no_bert(monkeypatch)
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify",
        lambda *a, **k: RouteResult(intent="fridge_status", reason="add"),
    )
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify_write_hint",
        lambda *a, **k: "write",
    )
    decision = resolve_turn("帮我把牛奶加到冰箱")
    assert decision.write_hint == "write"
    # 兼容直接返回动作名；非法值清零
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify_write_hint",
        lambda *a, **k: "add_fridge_item",
    )
    assert resolve_turn("帮我把牛奶加到冰箱").write_hint == "add_fridge_item"
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify_write_hint",
        lambda *a, **k: "rm_rf",
    )
    assert resolve_turn("帮我把牛奶加到冰箱").write_hint == ""
    # 非写流程意图不额外调用写轮提示
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify",
        lambda *a, **k: RouteResult(intent="guide", reason="x"),
    )
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify_write_hint",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("non-write intent must not call hint")),
    )
    assert resolve_turn("随便聊聊").write_hint == ""


def test_bert_qwen_consensus_and_dispute_arbitration(monkeypatch) -> None:
    monkeypatch.setattr("app.agents.understanding.resolver._bundle", lambda: {"stub": True})
    # 一致：采信共识，source=bert 并带上 BERT 置信度
    monkeypatch.setattr(
        "app.agents.understanding.resolver.predict_intent",
        lambda text: {"intent": "fridge_status", "confidence": 0.88, "source": "bert"},
    )
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify",
        lambda *a, **k: RouteResult(intent="fridge_status", reason="q"),
    )
    decision = resolve_turn("冰箱里有什么临期的")
    assert decision.source == "bert"
    assert decision.reason == "consensus_bert_qwen"
    assert decision.confidence == 0.88

    # 不一致：主模型仲裁（fast=False），保留 qwen 结果作为参考
    seen: list[bool] = []

    def clf(text, *, previous_workflow="", draft_action="", fast=True):
        seen.append(fast)
        return RouteResult(intent="meals" if fast else "profile", reason="x")

    monkeypatch.setattr("app.agents.understanding.classify.classify", clf)
    monkeypatch.setattr(
        "app.agents.understanding.resolver.predict_intent",
        lambda text: {"intent": "guide", "confidence": 0.98, "source": "bert"},
    )
    decision = resolve_turn("把忌口里的香菜去掉")
    assert seen == [True, False]
    assert decision.intent == "profile"
    assert decision.source == "llm"
    assert "arbitrate" in decision.reason

    # 仲裁失败：保留 qwen 结果并标 degraded
    def flaky(text, *, previous_workflow="", draft_action="", fast=True):
        if fast:
            return RouteResult(intent="meals", reason="q")
        raise RuntimeError("arbiter down")

    monkeypatch.setattr("app.agents.understanding.classify.classify", flaky)
    decision = resolve_turn("把午餐删了")
    assert decision.intent == "meals"
    assert decision.source == "qwen"
    assert decision.degraded is True
    assert "arbiter_failed" in decision.degraded_detail


def test_qwen_failed_uses_bert_prior(monkeypatch) -> None:
    monkeypatch.setattr("app.agents.understanding.resolver._bundle", lambda: {"stub": True})
    monkeypatch.setattr(
        "app.agents.understanding.resolver.predict_intent",
        lambda text: {"intent": "fridge_status", "confidence": 0.88, "source": "bert"},
    )

    def boom(*_a, **_k):
        raise RuntimeError("ollama down")

    monkeypatch.setattr("app.agents.understanding.classify.classify", boom)
    decision = resolve_turn("冰箱里有什么临期的")
    assert decision.intent == "fridge_status"
    assert decision.source == "bert"
    assert decision.degraded is True
    assert "qwen_failed" in decision.degraded_detail


def test_understand_node_decides_once_and_ledger_has_source(monkeypatch) -> None:
    _no_bert(monkeypatch)
    from langchain_core.messages import HumanMessage

    from app.agents.kernel.graph import understand_node
    from app.agents.observability.ledger import ledger_for_result
    from app.agents.understanding import resolver as resolver_mod

    calls = {"n": 0}
    real = resolver_mod.resolve_turn

    def counting(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr("app.agents.kernel.graph.resolve_turn", counting)
    state = {
        "messages": [HumanMessage(content="帮我把西红柿删了")],
        "user_id": 1,
        "session_id": "",
        "active_workflow": "",
        "previous_workflow": "",
    }
    out = asyncio.run(understand_node(state))
    # 一轮只判定一次：understand 是图内唯一判定入口，prepare_run 不再预判。
    assert calls["n"] == 1
    assert out["intent"] == "fridge_status"
    assert out["intent_decision"]["source"]
    ledger = ledger_for_result(
        {
            "intent_decision": out["intent_decision"],
            "intent": out["intent"],
            "user_id": 1,
            "session_id": "s",
            "agent_rounds": 1,
            "agent_tool_calls": [],
            "skill_tools": [],
        }
    )
    assert ledger["intent"]["source"] == out["intent_decision"]["source"]
    assert ledger["degraded"]["flag"] is True
    assert ledger["agent"]["rounds"] == 1


def test_prepare_run_has_no_decision_entry(monkeypatch) -> None:
    _no_bert(monkeypatch)
    from app.agents.kernel import runtime

    _graph, _config, payload = asyncio.run(
        runtime.prepare_run(
            user_id=1,
            session_id="",
            packed_messages=[{"role": "user", "content": "帮我把西红柿删了"}],
            tools=[],
            previous_workflow="",
            active_workflow="",
            checkpointer=None,
            thread_id="1:no-decision",
        )
    )
    # prepare_run 不再判定意图、不再回填 intent_decision / forced_intent。
    assert "intent_decision" not in payload
    assert "intent" not in payload
    assert "forced_intent" not in payload


def test_ledger_failure_does_not_break_answer(monkeypatch) -> None:
    from langchain_core.messages import AIMessage

    from app.agents.kernel import result as result_mod

    def boom(*_a, **_k):
        raise RuntimeError("ledger serialization down")

    monkeypatch.setattr(result_mod, "ledger_for_result", boom)
    out = result_mod.result_payload({"messages": [AIMessage(content="少盐多喝水。")], "intent": "guide"}, "")
    assert out["answer"] == "少盐多喝水。"
    assert "decision" not in out["meta"]


def test_agent_max_rounds_caps_tool_loop(monkeypatch) -> None:
    from app.agents.kernel import graph as graph_mod

    class _Settings:
        agent_max_rounds = 1

    monkeypatch.setattr(graph_mod, "get_settings", lambda: _Settings())
    out = asyncio.run(
        graph_mod.agent_model_node(
            {"intent": "chitchat", "agent_rounds": 1, "messages": [], "user_id": 1, "session_id": "s"}
        )
    )
    msg = out["messages"][0]
    assert "上限" in msg.content
    assert not getattr(msg, "tool_calls", None)


def test_agent_tools_bind_call_and_concurrent_isolation() -> None:
    import json

    from langchain_core.messages import AIMessage
    from langchain_core.tools import tool

    from app.agents.kernel.context import bind_call
    from app.agents.kernel.graph import agent_tools_node

    def make_tool(uid: int):
        @tool("get_profile")
        async def get_profile(payload: str = "") -> str:
            """返回档案。"""
            from app.agents.kernel.context import current_state

            return json.dumps({"uid": uid, "state_uid": current_state().get("user_id")}, ensure_ascii=False)

        return get_profile

    async def run(uid: int):
        bind_call(tools=[make_tool(uid)], state={"user_id": uid})
        state = {
            "user_id": uid,
            "session_id": f"s{uid}",
            "intent": "profile",
            "messages": [
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "get_profile", "args": {}, "id": f"call-{uid}", "type": "tool_call"}
                    ],
                )
            ],
        }
        out = await agent_tools_node(state)
        return json.loads(out["messages"][0].content)

    async def main():
        return await asyncio.gather(run(1), run(2))

    first, second = asyncio.run(main())
    # 两个用户并发：各自工具表与 state 不串号
    assert first == {"uid": 1, "state_uid": 1}
    assert second == {"uid": 2, "state_uid": 2}


def test_turn_ledger_sections_and_debug_card_detail() -> None:
    from langchain_core.messages import HumanMessage

    from app.agents.observability import ledger as L

    L.reset_turn_observability()
    L.note_commit("approve", "delete_meal", {"ok": True})
    state = {
        "user_id": 7,
        "session_id": "s1",
        "messages": [HumanMessage("今天吃什么"), HumanMessage("再来一句")],
        "intent_decision": {
            "intent": "refuse_or_handoff",
            "source": "boundary",
            "confidence": None,
            "reason": "hard_boundary",
            "degraded": False,
            "degraded_detail": "",
            "write_hint": "",
        },
        "prefetch": {"tools": ["get_profile"], "ok": True, "ms": 12},
        "agent_rounds": 2,
        "agent_tool_calls": [{"name": "get_profile", "guarded": False}],
        "agent_ms": 34,
        "skill_tools": ["get_profile"],
        "rewrite": {"changed": True, "ms": 5},
    }
    led = L.ledger_for_result(state)
    assert led["turn"] == 2
    assert led["boundary"] == {"inject": False, "medical": True, "label": False}
    assert led["rewrite"] == {"changed": True, "ms": 5}
    assert led["prefetch"]["ms"] == 12
    assert led["agent"]["ms"] == 34
    assert led["commit"] == {"decision": "approve", "name": "delete_meal", "result": {"ok": True}}
    assert led["ms"]["total"] >= 0
    # 默认 debug=false：card 只记 keys，不记参数值
    L.note_card("patch_profile", [{"weight_kg": 66}], debug=False)
    led = L.ledger_for_result(state)
    assert led["card"] == {"name": "patch_profile", "rows": 1, "keys": ["weight_kg"]}
    assert "values" not in led["card"]
    # debug=true 才附带参数值
    L.note_card("patch_profile", [{"weight_kg": 66}], debug=True)
    assert L.ledger_for_result(state)["card"]["values"] == [{"weight_kg": 66}]


def test_debug_scope_enables_step_events_and_publish_ledger(monkeypatch) -> None:
    from app.agents.observability import events
    from app.agents.writes.messages import _cards
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "debug_assistant", False)
    captured: list[dict] = []
    monkeypatch.setattr(
        "langgraph.config.get_stream_writer", lambda: (lambda payload: captured.append(payload))
    )
    assert not events.is_debug()
    events.step("card", name="x")
    assert captured == []
    with events.debug_scope(True):
        assert events.is_debug()
        _cards("delete_meal", [{"meal_id": 5}])
        events.step("commit", name="delete_meal", decision="approve")
    stages = [item["stage"] for item in captured]
    assert "card" in stages and "commit" in stages
    assert not events.is_debug()

    # 账本写入点 3：Langfuse metadata 追加 decision 键
    from app.llm import trace

    meta_seen: dict = {}
    monkeypatch.setattr(trace, "set_trace_metadata", lambda **kw: meta_seen.update(kw))
    from app.agents.observability.ledger import publish_ledger

    publish_ledger({"trace_id": "t1", "intent": {"value": "meals"}})
    assert meta_seen["decision"]["trace_id"] == "t1"


def test_metrics_record_intent_decisions(monkeypatch) -> None:
    _no_bert(monkeypatch)
    from app.agents.observability import metrics

    metrics.reset()
    resolve_turn("冰箱里有什么临时的")
    snap = metrics.snapshot()
    assert snap["counters"].get("intent.decisions", 0) >= 1
    assert any(name.startswith("intent.source.") for name in snap["counters"])
    assert snap["avg_ms"].get("intent.ms", 0) >= 0


def test_ground_answer_switch_and_ledger_commit(monkeypatch) -> None:
    import json

    from langchain_core.messages import AIMessage, ToolMessage

    from app.agents.kernel.result import result_payload
    from app.core.config import get_settings

    msgs = [
        AIMessage(content="今天热量 999 千卡"),
        ToolMessage(content='{"calories": 100}', name="nutrition_summary", tool_call_id="1"),
    ]
    on = result_payload({"messages": msgs, "intent": "nutrition"}, "")
    assert "以系统查询结果为准" in on["answer"]
    # 显式开关可关闭数字核验（默认开启，行为不变）
    monkeypatch.setattr(get_settings(), "assistant_ground_answer", False)
    off = result_payload({"messages": msgs, "intent": "nutrition"}, "")
    assert off["answer"] == "今天热量 999 千卡"
    # 账本 commit 段从写工具 ToolMessage 提取（只作观测）
    commit_msg = ToolMessage(
        content=json.dumps({"committed": True, "name": "delete_meal", "result": {"ok": True}}),
        name="delete_meal",
        tool_call_id="2",
    )
    out = result_payload({"messages": [AIMessage(content="已删除。"), commit_msg], "intent": "meals"}, "")
    commit = out["meta"]["decision"]["commit"]
    assert commit["name"] == "delete_meal"
    assert commit["decision"] == "approve"
    assert commit["result"] == {"ok": True}


def test_step_events_cover_understand_and_agent(monkeypatch) -> None:
    from langchain_core.messages import HumanMessage

    from app.agents.kernel.graph import agent_model_node, understand_node
    from app.agents.observability import events as events_mod

    monkeypatch.setattr(events_mod, "_enabled", lambda: True)
    captured: list[dict] = []
    monkeypatch.setattr(
        "langgraph.config.get_stream_writer", lambda: (lambda payload: captured.append(payload))
    )
    _no_bert(monkeypatch)

    class _Model:
        def bind_tools(self, tools):
            return self

        async def ainvoke(self, messages):
            from langchain_core.messages import AIMessage

            return AIMessage(content="好的")

    monkeypatch.setattr("app.agents.orchestrator.get_chat_model", lambda: _Model())
    state = {
        "messages": [HumanMessage(content="你好")],
        "user_id": 1,
        "session_id": "",
        "active_workflow": "",
        "previous_workflow": "",
    }
    out = asyncio.run(understand_node(state))
    asyncio.run(agent_model_node({**state, **out}))
    stages = [item.get("stage") for item in captured]
    assert "understand" in stages
    assert "agent" in stages


def test_iter_with_debug_stream_scope() -> None:
    import asyncio

    from app.agents.observability import events

    async def gen():
        yield events.is_debug()

    async def collect(pair):
        return [flag async for flag in events.iter_with_debug(pair, True)]

    assert asyncio.run(collect(gen())) == [True]
    assert not events.is_debug()


def test_graph_nodes_bind_trace_parent_context() -> None:
    import inspect

    from opentelemetry.trace import NonRecordingSpan, SpanContext

    from app.agents.kernel import graph
    from app.agents.observability import spans

    # 节点 wrapper 暴露 config 形参，LangGraph 才会传入当前节点 RunnableConfig
    for node in (graph.understand_node, graph.prefetch_node, graph.agent_model_node, graph.agent_tools_node):
        assert "config" in inspect.signature(node).parameters

    node_span = NonRecordingSpan(SpanContext(trace_id=1, span_id=2, is_remote=False))

    class _Obs:
        _otel_span = node_span

    class _Handler:
        _runs = {"rid": _Obs()}

    class _Callbacks:
        parent_run_id = "rid"
        handlers = [_Handler()]

    cfg = {"callbacks": _Callbacks()}
    assert spans.current_trace_parent() is None
    with spans.trace_parent_from_config(cfg):
        assert spans.current_trace_parent() is not None
    assert spans.current_trace_parent() is None
    # 无 Langfuse 配置/无回调时安全空跑
    with spans.trace_parent_from_config({}):
        assert spans.current_trace_parent() is None


def test_bert_high_confidence_shortcut_skips_qwen(monkeypatch) -> None:
    monkeypatch.setattr("app.agents.understanding.resolver._bundle", lambda: {"stub": True})
    monkeypatch.setattr(
        "app.agents.understanding.resolver.predict_intent",
        lambda text: {"intent": "fridge_status", "confidence": 0.93, "source": "bert"},
    )

    def must_not_call(*_a, **_k):
        raise AssertionError("BERT >= 0.9 时不应再调用 qwen1.5b")

    monkeypatch.setattr("app.agents.understanding.classify.classify", must_not_call)
    monkeypatch.setattr("app.agents.understanding.classify.classify_write_hint", must_not_call)
    decision = resolve_turn("冰箱里有什么快过期的")
    assert decision.intent == "fridge_status"
    assert decision.source == "bert"
    assert decision.reason == "bert_high_confidence_skip_qwen"
    assert decision.confidence == 0.93
    assert decision.write_hint == ""

    # guide/meal_plan/nutrition 在黄金集高置信仍会误判，保留 qwen 共识复核
    monkeypatch.setattr(
        "app.agents.understanding.resolver.predict_intent",
        lambda text: {"intent": "nutrition", "confidence": 0.99, "source": "bert"},
    )
    seen: list[bool] = []

    def clf(text, *, previous_workflow="", draft_action="", fast=True):
        seen.append(fast)
        return RouteResult(intent="nutrition", reason="q")

    monkeypatch.setattr("app.agents.understanding.classify.classify", clf)
    decision = resolve_turn("今天热量够不够")
    assert seen == [True]
    assert decision.source == "bert"
    assert decision.reason == "consensus_bert_qwen"
