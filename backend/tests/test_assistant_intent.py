"""助手意图：规则短路单测。"""

from app.agents.intent import resolve_intent, rule_route


def test_rule_routes_medical_and_fridge() -> None:
    assert rule_route("帮我确诊一下是不是糖尿病") == "refuse_or_handoff"
    assert rule_route("冰箱里有什么临期的") == "fridge_status"
    assert rule_route("每天吃多少盐") is None


def test_forced_intent_wins() -> None:
    assert resolve_intent("随便问问", forced="fridge_status") == "fridge_status"


def test_resolve_intent_accepts_previous_workflow_arg() -> None:
    # 规则命中时不打 LLM；只确认 previous_workflow 形参可用
    assert resolve_intent("冰箱里有什么临期的", previous_workflow="guide") == "fridge_status"
