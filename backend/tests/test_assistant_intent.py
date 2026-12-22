"""助手意图：规则短路单测。"""

from app.agents.intent import resolve_intent, rule_route


def test_rule_routes_medical_and_fridge() -> None:
    assert rule_route("帮我确诊一下是不是糖尿病") == "refuse_or_handoff"
    assert rule_route("冰箱里有什么临期的") == "fridge_status"
    assert rule_route("帮我删除这个胡萝卜") == "fridge_status"
    assert rule_route("帮我把西红柿删了") == "fridge_status"
    assert rule_route("把午餐删了") == "meals"
    assert rule_route("给我加一份胡萝卜") == "fridge_status"
    assert rule_route("帮我加个西红柿") == "fridge_status"
    assert rule_route("帮我把这个物品加进去") == "fridge_status"
    assert rule_route("把黄瓜的到期日改成明天") == "fridge_status"
    assert rule_route("删除这餐") == "meals"
    assert rule_route("删除昨天的午餐") == "meals"
    assert rule_route("复刻昨天的午餐") == "meals"
    assert rule_route("你也没删啊", "fridge_status") == "fridge_status"
    assert rule_route("每天吃多少盐") == "guide"
    assert rule_route("今天吃了多少") == "meals"
    assert rule_route("把忌口里的香菜去掉") == "profile"
    assert rule_route("生成一周方案") == "meal_plan"
    assert rule_route("今晚吃什么") == "kitchen"
    assert rule_route("今日食韵") == "shiyun"
    assert rule_route("帮我看看配料表") == "label"
    assert rule_route("你好") == "chitchat"
    assert rule_route("谢谢") == "chitchat"


def test_forced_intent_wins() -> None:
    assert resolve_intent("随便问问", forced="fridge_status") == "fridge_status"


def test_resolve_intent_accepts_previous_workflow_arg() -> None:
    # 规则命中时不打 LLM；只确认 previous_workflow 形参可用
    assert resolve_intent("冰箱里有什么临期的", previous_workflow="guide") == "fridge_status"


def test_profile_weight_change_and_contradiction_route_deterministically() -> None:
    assert rule_route("我现在胖了两斤") == "profile"
    assert resolve_intent("我现在胖了两斤", previous_workflow="profile") == "profile"
    assert resolve_intent("没变啊", previous_workflow="profile") == "profile"


def test_ack_stays_on_previous_write_workflow() -> None:
    assert rule_route("确定", "fridge_status") == "fridge_status"
    assert rule_route("确认", "profile") == "profile"
    assert rule_route("确定") is None
