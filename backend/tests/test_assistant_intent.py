"""助手意图：规则短路单测。"""

from app.ai.assistant.intent import resolve_intent, rule_route


def test_rule_routes_medical_and_fridge() -> None:
    assert rule_route("帮我确诊一下是不是糖尿病") == "refuse_or_handoff"
    assert rule_route("冰箱里有什么临期的") == "fridge_status"
    assert rule_route("每天吃多少盐") is None


def test_forced_intent_wins() -> None:
    assert resolve_intent("随便问问", forced="fridge_status") == "fridge_status"
