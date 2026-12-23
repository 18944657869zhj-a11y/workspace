"""膳食方案写准备：预览/保存方案与替换某一餐。"""

from __future__ import annotations

from typing import Any

from app.agents.kernel.runtime import invoke_tool
from app.agents.writes.extract import match_plan_item, parse_meal_type
from app.agents.writes.messages import _ask, _card
from app.tools.draft import last_plan_draft, remember_plan_draft


async def prepare_meal_plan(ctx: dict[str, Any], action: str) -> dict[str, Any]:
    text, named, user_id, extracted = (
        ctx["text"],
        ctx["named"],
        ctx["user_id"],
        ctx["extracted"],
    )
    # 保存优先复用最近预览草稿；没有有效草稿时，两种动作都先走只读预览。
    draft = last_plan_draft(user_id) if action == "save_meal_plan" else None
    if not (isinstance(draft, dict) and draft.get("days")):
        plan_type = extracted.get("plan_type") if extracted.get("plan_type") in {"day", "week"} else (
            "week" if "周" in text else "day"
        )
        preview = named.get("preview_meal_plan")
        if preview is None:
            return _ask("现在没法生成膳食方案，请稍后再试。")
        # use_fridge 只影响推荐内容，不在预览阶段改冰箱或保存方案。
        draft = await invoke_tool(preview, {"plan_type": plan_type, "use_fridge": True})
        if isinstance(draft, dict):
            # 按用户保存预览，供续跑和确认时复核，防止同一句“保存”生成另一份方案。
            remember_plan_draft(user_id, draft)
    if not (isinstance(draft, dict) and draft.get("days")):
        return _ask("方案草稿不完整，请重新生成一次。")
    # 即使用户说“生成”，也只有 save_meal_plan 会进入确认卡；preview 动作本身不落库。
    return _card("save_meal_plan", {"draft": draft})


async def prepare_replace_plan_item(ctx: dict[str, Any]) -> dict[str, Any]:
    text, named, plan, extracted = ctx["text"], ctx["named"], ctx["plan"], ctx["extracted"]
    # 替换目标必须是已保存方案里的唯一真实项，预览草稿自身没有可替换的数据库 id。
    item = match_plan_item(
        plan,
        meal_type=str(extracted.get("meal_type") or parse_meal_type(text)),
        dish_name=str(extracted.get("dish_name") or ""),
    )
    if item is None or not item.get("id"):
        return _ask("没有找到要替换的那一餐。请先保存方案，并说明要换早餐、午餐还是晚餐。")
    preview = named.get("preview_replace_plan_item")
    if preview is None:
        return _ask("现在没法预览换餐，请稍后再试。")
    # 预览原因保留本轮语境并限长；item_id 来自实时方案行，而非用户序号。
    draft = await invoke_tool(preview, {"item_id": int(item["id"]), "reason": text[:80] or "换个口味"})
    if not (isinstance(draft, dict) and draft.get("dish_name")):
        return _ask("替换草稿不完整，请再说一次要换哪一餐。")
    # 确认卡同时携带目标和预览结果，批准后才调用 apply 覆盖该方案项。
    return _card("apply_replace_plan_item", {"item_id": int(item["id"]), "draft": draft})
