"""餐食写准备：记餐 / 复刻 / 删除某餐。"""

from __future__ import annotations

from typing import Any

from app.agents.writes.extract import (
    MEAL_EN,
    clean_food_name,
    fill_meal_weights,
    match_meal,
)
from app.agents.writes.messages import _ask, _card


def prepare_log_meal(ctx: dict[str, Any]) -> dict[str, Any]:
    extracted = ctx["extracted"]
    foods = []
    # 逐条清洗模型/规则候选，非字典和无名称项目直接丢弃，非法克重回到待补值状态。
    for item in extracted.get("foods") or []:
        if not isinstance(item, dict):
            continue
        name = clean_food_name(item.get("name"))
        try:
            weight = float(item.get("weight_g") or 0)
        except (TypeError, ValueError):
            weight = 0
        if name:
            foods.append({"name": name, "weight_g": weight, "count": item.get("count") or 1})
    foods = fill_meal_weights(foods)
    if not foods:
        # 完全不知道吃了什么时不能用默认食物填卡；保留餐次草稿等待下一轮回答。
        asked = _ask("请告诉我这餐吃了什么。克重不知道也可以，确认卡上会按常见份量先填。")
        asked["draft"] = {
            "action": "log_meal",
            "meal_type": extracted.get("meal_type") if extracted.get("meal_type") in MEAL_EN else "",
            "foods": [],
        }
        return asked
    # 餐次非法或缺失时才用午餐默认，食物和克重已可在确认前编辑。
    meal_type = extracted.get("meal_type") if extracted.get("meal_type") in MEAL_EN else "lunch"
    return _card("log_meal", {"foods": foods, "meal_type": meal_type})


async def prepare_clone_or_delete(ctx: dict[str, Any], action: str) -> dict[str, Any]:
    meals, extracted = ctx["meals"], ctx["extracted"]
    # 第一遍尽量用日期+餐次+菜名精确定位，避免跨天同名菜造成误删或误复刻。
    meal = match_meal(
        meals,
        meal_date=str(extracted.get("meal_date") or ""),
        meal_type=str(extracted.get("meal_type") or ""),
        dish_name=str(extracted.get("dish_name") or ""),
    )
    if meal is None:
        meal = match_meal(meals, dish_name=str(extracted.get("dish_name") or ""))
    if meal is None:
        return _ask("没有找到对应餐次，请说明是哪一天的哪一餐。")
    # 真正参数来自唯一历史行的 meal_id，而不是用户口述序号。
    args: dict[str, Any] = {"meal_id": int(meal["meal_id"])}
    if action == "clone_meal":
        # 复刻未指定新餐次时保持原餐次，避免默认午餐改变历史语义。
        target = extracted.get("meal_type") if extracted.get("meal_type") in MEAL_EN else meal.get("meal_type")
        args["meal_type"] = target
    return _card(action, args)
