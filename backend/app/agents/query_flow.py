"""查询固定节点：意图确认后先取真实数据，回答阶段不再让模型自己决定调不调工具。"""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool

LOAD_INTENTS = (
    "guide",
    "fridge_status",
    "meals",
    "nutrition",
    "profile",
    "meal_plan",
    "kitchen",
    "shiyun",
)

_FACT_PREFIX = "当前真实数据，回答只能依据这些数字和事实，禁止改写或补造：\n"


def _last_user_text(messages: list[Any]) -> str:
    for msg in reversed(messages or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


def _tools(tools: list[BaseTool] | tuple[BaseTool, ...]) -> dict[str, BaseTool]:
    return {tool.name: tool for tool in tools}


async def _invoke(tool: BaseTool, args: dict[str, Any] | None = None) -> Any:
    raw = await tool.ainvoke(args or {})
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"raw": raw}
    return raw


async def _load_kitchen(named: dict[str, BaseTool], text: str) -> Any:
    if "盲盒" in text:
        return await _invoke(named["blind_box"])
    if "清库存" in text:
        return await _invoke(named["clear_stock_recipes"])
    if "怎么做" in text or "做法" in text:
        return await _invoke(named["cooking_steps"], {"dish_name": text, "ingredients": ""})
    if "换" in text:
        return await _invoke(named["replace_dish"], {"dish_name": text, "reason": text[:80] or "换个口味"})
    meal_type = "breakfast" if "早" in text else "lunch" if "午" in text else "dinner"
    return await _invoke(named["suggest_recipes"], {"meal_type": meal_type, "people_count": 2})


async def load_intent_facts(intent: str, state: dict[str, Any], tools: list[BaseTool]) -> dict[str, Any]:
    named = _tools(tools)
    text = _last_user_text(list(state.get("messages") or []))
    facts: dict[str, Any] = {}
    guide_raw = ""
    if intent == "fridge_status":
        facts["fridge_list"] = await _invoke(named["fridge_list"])
        facts["fridge_alerts"] = await _invoke(named["fridge_alerts"])
        facts["profile"] = await _invoke(named["get_profile"])
    elif intent == "meals":
        facts["meals_today"] = await _invoke(named["meals_today"])
        facts["meals_history"] = await _invoke(named["meals_history"], {"days": 7})
        facts["profile"] = await _invoke(named["get_profile"])
    elif intent == "nutrition":
        facts["nutrition_summary"] = await _invoke(named["nutrition_summary"])
        facts["nutrition_trend"] = await _invoke(named["nutrition_trend"], {"days": 7})
        facts["nutrition_advice"] = await _invoke(named["nutrition_advice"])
    elif intent == "profile":
        facts["profile"] = await _invoke(named["get_profile"])
    elif intent == "meal_plan":
        facts["latest_meal_plan"] = await _invoke(named["latest_meal_plan"])
        facts["profile"] = await _invoke(named["get_profile"])
    elif intent == "guide":
        guide_raw = await named["ask_guide"].ainvoke({"question": text or "膳食指南"})
        facts["guide"] = json.loads(guide_raw) if isinstance(guide_raw, str) else guide_raw
    elif intent == "shiyun":
        day = re.search(r"(\d{4}-\d{2}-\d{2})", text or "")
        facts["shiyun"] = await _invoke(named["shiyun_today"], {"day": day.group(1)} if day else {})
    elif intent == "kitchen":
        facts["kitchen"] = await _load_kitchen(named, text)
        facts["profile"] = await _invoke(named["get_profile"])
    payload = json.dumps(facts, ensure_ascii=False, default=str)
    messages: list[Any] = [SystemMessage(content=_FACT_PREFIX + payload)]
    if intent == "guide" and guide_raw:
        messages.append(ToolMessage(content=guide_raw if isinstance(guide_raw, str) else payload, name="ask_guide", tool_call_id="guide"))
    return {"messages": messages}


def make_load_node(intent: str, tools: list[BaseTool]):
    async def _load(state: dict[str, Any]) -> dict[str, Any]:
        return await load_intent_facts(intent, state, tools)

    return _load
