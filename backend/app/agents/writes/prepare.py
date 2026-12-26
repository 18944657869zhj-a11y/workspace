"""写准备器：理解槽位 + 实时目录，再按 action 分派到 handlers/* 生成确认卡或追问。"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import BaseTool

from app.agents.kernel.runtime import invoke_tool
from app.agents.writes.extract import relative_weight_kg
from app.agents.writes.handlers.fridge import prepare_add, prepare_delete, prepare_update
from app.agents.writes.handlers.meal import prepare_clone_or_delete, prepare_log_meal
from app.agents.writes.handlers.nutrition import prepare_weekly_report
from app.agents.writes.handlers.plan import prepare_meal_plan, prepare_replace_plan_item
from app.agents.writes.handlers.profile import prepare_patch_profile
from app.agents.writes.messages import _ASK, _ask, _tools
from app.agents.writes.policy import WriteExtract


async def _write_catalog(intent: str, named: dict[str, BaseTool]):
    # 写准备阶段先取实时事实，用真实对象约束程序匹配；本函数不调用任何写工具。
    fridge_items: list[dict[str, Any]] = []
    meals: list[dict[str, Any]] = []
    plan: dict[str, Any] | None = None
    catalog = ""
    if intent == "fridge_status" and "fridge_list" in named:
        fridge_items = list((await invoke_tool(named["fridge_list"])).get("items") or [])
        # 给模型的目录只保留定位所需摘要；seq 用于理解用户展示序号，id 最终由程序从命中行读取。
        catalog = json.dumps(
            [{"id": row.get("id"), "name": row.get("name"), "seq": row.get("seq")} for row in fridge_items],
            ensure_ascii=False,
        )
    elif intent == "meals" and "meals_history" in named:
        # 删除和复刻只在最近七天的候选中消歧，找不到时要求用户补充日期和餐次。
        meals = list((await invoke_tool(named["meals_history"], {"days": 7})).get("meals") or [])
        catalog = json.dumps(
            [
                {
                    "meal_id": row.get("meal_id"),
                    "meal_date": row.get("meal_date"),
                    "meal_type": row.get("meal_type"),
                    "items": [item.get("name") for item in row.get("items") or []],
                }
                for row in meals
            ],
            ensure_ascii=False,
        )
    elif intent == "meal_plan" and "latest_meal_plan" in named:
        # 替换只能针对已保存的最新方案项，方案生成草稿走另一套 last_plan_draft。
        plan = (await invoke_tool(named["latest_meal_plan"])).get("plan")
        catalog = json.dumps(plan or {}, ensure_ascii=False)
    elif intent == "profile" and "get_profile" in named:
        # 当前档案供相对体重换算，patch 参数仍只保留用户指定字段。
        catalog = json.dumps(await invoke_tool(named["get_profile"]), ensure_ascii=False)
    return fridge_items, meals, plan, catalog


def _normalize_slots(extracted: dict[str, Any] | None, forced_action: str) -> dict[str, Any]:
    slots = WriteExtract().model_dump()
    if isinstance(extracted, dict):
        for key in slots:
            if key in extracted:
                slots[key] = extracted[key]
    action = forced_action or str(slots.get("action") or "")
    slots["action"] = action
    return slots


async def prepare_write(
    *,
    intent: str,
    text: str,
    tools: list[BaseTool],
    user_id: int,
    cache_text: str = "",
    draft: dict[str, Any] | None = None,
    forced_action: str = "",
    extracted: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # 返回结果只有两类：ask 继续收集信息，或带 interrupt 的确认卡；此函数本身绝不调用原始写工具。
    named = _tools(tools)
    slots = _normalize_slots(extracted, forced_action)
    current = cache_text or text
    fridge_items, meals, plan, catalog = await _write_catalog(intent, named)
    action = str(slots.get("action") or "")
    # 相对体重是字段清洗：模型没给绝对公斤数时，才用实时档案体重换算。
    if intent == "profile" and action == "patch_profile" and slots.get("weight_kg") is None:
        delta = relative_weight_kg(text)
        if delta is not None:
            current_weight = None
            try:
                profile = json.loads(catalog) if catalog else {}
                current_weight = profile.get("weight_kg")
            except (TypeError, ValueError, json.JSONDecodeError):
                current_weight = None
            if isinstance(current_weight, (int, float)) and current_weight > 0:
                slots["weight_kg"] = round(float(current_weight) + delta, 1)
    if slots.get("ask") and not action:
        return _ask(str(slots["ask"]))

    ctx: dict[str, Any] = {
        "intent": intent,
        "text": text,
        "current": current,
        "named": named,
        "extracted": slots,
        "fridge_items": fridge_items,
        "meals": meals,
        "plan": plan,
        "catalog": catalog,
        "draft": draft,
        "user_id": user_id,
        "tools": tools,
    }
    if action == "add_fridge_item":
        return await prepare_add(ctx)
    if action == "delete_fridge_item":
        return await prepare_delete(ctx)
    if action == "update_fridge_item":
        return await prepare_update(ctx)
    if action == "log_meal":
        return prepare_log_meal(ctx)
    if action in {"clone_meal", "delete_meal"}:
        return await prepare_clone_or_delete(ctx, action)
    if action == "patch_profile":
        return prepare_patch_profile(ctx)
    if action == "save_weekly_report":
        return prepare_weekly_report(ctx)
    if action in {"preview_meal_plan", "save_meal_plan"}:
        return await prepare_meal_plan(ctx, action)
    if action == "apply_replace_plan_item":
        return await prepare_replace_plan_item(ctx)
    return _ask(slots.get("ask") or _ASK.get(intent, "请再说一次要改的内容。"))
