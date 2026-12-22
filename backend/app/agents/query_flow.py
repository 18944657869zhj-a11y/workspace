"""查询固定节点：意图确认后先取核心事实；专科仍可再调查询工具补查。"""

# orchestrator 为 needs_load 专科创建本模块节点，工具由 runtime 绑定，结果写回共享 messages 后进入专科。
# 预取只调用查询/预览能力，不走写确认流程；它减少首轮遗漏事实，但不替代专科按需补查。
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import SystemMessage, ToolMessage
from langchain_core.tools import BaseTool

from app.agents.runtime import invoke_tool, last_user_text

# 这些意图会先走 load_* 预取节点，再进入专科生成回答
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

# 注入给专科的事实前缀：模型只能依据这些数字作答，禁止改写或补造
# runtime.ground_answer 也识别“当前真实数据”标记，用同一份消息核对回答中的数字。
_FACT_PREFIX = "当前真实数据，回答只能依据这些数字和事实，禁止改写或补造：\n"


def _tools(tools: list[BaseTool] | tuple[BaseTool, ...]) -> dict[str, BaseTool]:
    """按工具名建索引，预取时直接按名字调用。"""
    # 这里只按下文写死的查询工具名取用，不开放模型临场指定工具或动作。
    return {tool.name: tool for tool in tools}


async def _load_kitchen(named: dict[str, BaseTool], text: str) -> Any:
    """厨房查询按用户原话关键词分流：盲盒 / 清库存 / 做法 / 换菜，否则按早中晚推菜。"""
    # 关键词顺序决定复合句优先级，具体场景工具比普通推菜先执行。
    if "盲盒" in text:
        return await invoke_tool(named["blind_box"])
    if "清库存" in text:
        return await invoke_tool(named["clear_stock_recipes"])
    if "怎么做" in text or "做法" in text:
        # 做法查询把整句当菜名；食材留空，由工具自己从冰箱补
        return await invoke_tool(named["cooking_steps"], {"dish_name": text, "ingredients": ""})
    if "换" in text:
        # 换菜原因保留用户语境但限制长度，避免整段历史进入预览参数。
        return await invoke_tool(named["replace_dish"], {"dish_name": text, "reason": text[:80] or "换个口味"})
    # 没点明餐次时默认晚餐；人数固定 2，专科后续仍可再调工具改
    # 这里只决定预取初值，不把默认晚餐/两人当成用户已明确提供的事实。
    meal_type = "breakfast" if "早" in text else "lunch" if "午" in text else "dinner"
    return await invoke_tool(named["suggest_recipes"], {"meal_type": meal_type, "people_count": 2})


async def load_intent_facts(intent: str, state: dict[str, Any], tools: list[BaseTool]) -> dict[str, Any]:
    """按意图预取本轮核心事实，写入 SystemMessage；指南额外附一条 ToolMessage 方便引用。"""
    named = _tools(tools)
    # 使用最后一条用户消息而非全部历史，避免旧问题触发无关的预取分支。
    text = last_user_text(list(state.get("messages") or []))
    # facts 以工具名为键汇总，专科可看到来源；guide_raw 另外保留原始检索文本供引用提取。
    facts: dict[str, Any] = {}
    guide_raw = ""
    if intent == "fridge_status":
        # 冰箱查询同时带档案，方便专科对照过敏原和忌口
        facts["fridge_list"] = await invoke_tool(named["fridge_list"])
        facts["fridge_alerts"] = await invoke_tool(named["fridge_alerts"])
        facts["profile"] = await invoke_tool(named["get_profile"])
    elif intent == "meals":
        facts["meals_today"] = await invoke_tool(named["meals_today"])
        # 七天历史用于识别近期记录和复刻对象，不等于长期营养趋势。
        facts["meals_history"] = await invoke_tool(named["meals_history"], {"days": 7})
        facts["profile"] = await invoke_tool(named["get_profile"])
    elif intent == "nutrition":
        facts["nutrition_summary"] = await invoke_tool(named["nutrition_summary"])
        # 今日汇总与七天趋势同时提供，避免模型只看一天就判断长期达标。
        facts["nutrition_trend"] = await invoke_tool(named["nutrition_trend"], {"days": 7})
        facts["nutrition_advice"] = await invoke_tool(named["nutrition_advice"])
    elif intent == "profile":
        facts["profile"] = await invoke_tool(named["get_profile"])
    elif intent == "meal_plan":
        facts["latest_meal_plan"] = await invoke_tool(named["latest_meal_plan"])
        facts["profile"] = await invoke_tool(named["get_profile"])
    elif intent == "guide":
        # 指南走检索原文，不在这里让模型先写一篇
        # 保留 ainvoke 原始返回是因为 ToolMessage 需要原引用结构；SystemMessage 中则放解析后的事实对象。
        guide_raw = await named["ask_guide"].ainvoke({"question": text or "膳食指南"})
        facts["guide"] = json.loads(guide_raw) if isinstance(guide_raw, str) else guide_raw
    elif intent == "shiyun":
        # 用户点了具体日期就按那天取食韵，否则取当天
        # 只接受完整 YYYY-MM-DD，避免从“明天”等相对词猜日期；相对日期由专科补查。
        day = re.search(r"(\d{4}-\d{2}-\d{2})", text or "")
        facts["shiyun"] = await invoke_tool(named["shiyun_today"], {"day": day.group(1)} if day else {})
    elif intent == "kitchen":
        facts["kitchen"] = await _load_kitchen(named, text)
        facts["profile"] = await invoke_tool(named["get_profile"])
    # default=str 让日期等业务对象可进入消息，但不能把工具异常静默编码成正常事实。
    payload = json.dumps(facts, ensure_ascii=False, default=str)
    # SystemMessage 约束专科以预取事实为起点，并供最终数字核对使用。
    messages: list[Any] = [SystemMessage(content=_FACT_PREFIX + payload)]
    if intent == "guide" and guide_raw:
        # 指南引用编号依赖 ToolMessage，不能只塞进 SystemMessage
        # 固定 tool_call_id 只标识这次预取结果，便于 sources_from_tools 统一扫描工具消息。
        messages.append(ToolMessage(content=guide_raw if isinstance(guide_raw, str) else payload, name="ask_guide", tool_call_id="guide"))
    return {"messages": messages}


def make_load_node(intent: str):
    """生成某个意图的预取节点：绑当前工具和状态后再取事实。"""

    # 闭包固定专科意图，orchestrator 因而能为每个 load_* 注册相同接口的独立节点。
    async def _load(state: dict[str, Any]) -> dict[str, Any]:
        from app.agents.call_ctx import bind_call, current_tools

        tools = current_tools()
        # 预取工具从会话上下文取 user_id，必须先把本轮 state 绑上
        # 同时回绑工具可保证续跑或嵌套子图后仍使用当前请求实例。
        bind_call(state=dict(state), tools=tools)
        # 返回增量 messages，由 AssistantState 的合并器追加到父图而不是覆盖历史。
        return await load_intent_facts(intent, state, tools)

    return _load
