"""意图理解契约：边界/黏性/模型通道/兜底/单次判定。规则快照断言已迁黄金集。"""

from __future__ import annotations

import asyncio

from app.agents.intent import resolve_intent
from app.agents.understanding.classify import RouteResult
from app.agents.understanding.resolver import resolve_turn


def _no_bert(monkeypatch) -> None:
    # 测试环境不依赖本地 BERT 模型包；缺失时 resolver 必须打 degraded 标记并继续。
    monkeypatch.setattr("app.agents.understanding.resolver._bundle", lambda: None)


def test_forced_intent_wins(monkeypatch) -> None:
    _no_bert(monkeypatch)
    decision = resolve_turn("随便问问", forced="fridge_status")
    assert decision.intent == "fridge_status"
    assert decision.source == "forced"
    assert resolve_intent("随便问问", forced="fridge_status") == "fridge_status"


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
        lambda text: {"intent": "fridge_status", "confidence": 0.93, "source": "bert"},
    )
    monkeypatch.setattr(
        "app.agents.understanding.classify.classify",
        lambda *a, **k: RouteResult(intent="fridge_status", reason="q"),
    )
    decision = resolve_turn("冰箱里有什么临期的")
    assert decision.source == "bert"
    assert decision.reason == "consensus_bert_qwen"
    assert decision.confidence == 0.93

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
        lambda text: {"intent": "fridge_status", "confidence": 0.95, "source": "bert"},
    )

    def boom(*_a, **_k):
        raise RuntimeError("ollama down")

    monkeypatch.setattr("app.agents.understanding.classify.classify", boom)
    decision = resolve_turn("冰箱里有什么临期的")
    assert decision.intent == "fridge_status"
    assert decision.source == "bert"
    assert decision.degraded is True
    assert "qwen_failed" in decision.degraded_detail


def test_prepare_run_decides_once_and_route_reuses_decision(monkeypatch) -> None:
    _no_bert(monkeypatch)
    from app.agents import orchestrator, runtime

    calls = {"n": 0}
    real = orchestrator.resolve_turn

    def counting(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr("app.agents.orchestrator.resolve_turn", counting)
    _graph, _config, payload = asyncio.run(
        runtime.prepare_run(
            user_id=1,
            session_id="single-pass",
            packed_messages=[{"role": "user", "content": "帮我把西红柿删了"}],
            forced_intent=None,
            tools=[],
            previous_workflow="",
            active_workflow="",
            checkpointer=None,
            thread_id="1:single-pass",
        )
    )
    assert calls["n"] == 1
    assert payload["intent_decision"]["source"]
    assert payload["intent"] == "fridge_status"
    # 账本从 state.intent_decision 取 source/degraded，不再依赖图节点名。
    from app.agents.observability.ledger import ledger_for_result

    ledger = ledger_for_result(
        {"intent_decision": payload["intent_decision"], "user_id": 1, "session_id": "single-pass"}
    )
    assert ledger["intent"]["source"] == payload["intent_decision"]["source"]
    assert ledger["degraded"]["flag"] is True
    # route 节点只读 state 里已产出的决策，不再第二次调用 resolver。
    asyncio.run(orchestrator._route_node(payload))
    assert calls["n"] == 1
