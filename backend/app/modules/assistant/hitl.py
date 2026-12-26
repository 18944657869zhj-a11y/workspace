"""确认卡补全：把当前库存、餐次、营养预览填进 interrupt payload。

写工具在 interrupt 前只拿到模型生成的参数，这里按工具名回查真实业务对象，
补上 current（现状）、nutrition_preview（营养预览）或 missing_target（目标不存在），
让前端确认卡能展示「改前/改后」并阻止对不存在对象的误操作。全程只读，不落库。
"""

from __future__ import annotations

import json
from typing import Any

from app.infra.db import SessionProvider, open_session
from app.tools.common import preview_log_meal
from app.tools.draft import last_plan_draft
from app.modules.fridge.service import FridgeService
from app.modules.meal_plan.service import MealPlanService
from app.modules.meals.service import MealService


def plan_draft(raw: Any) -> dict[str, Any]:
    """把确认卡里可能是 JSON 字符串的 draft 解析成 dict；非法输入退化为空字典。"""
    draft = raw
    if isinstance(draft, str):
        try:
            draft = json.loads(draft)
        except json.JSONDecodeError:
            # 模型可能输出截断或非 JSON 字符串，视作没有可用草稿
            draft = {}
    return draft if isinstance(draft, dict) else {}


def enrich_interrupt(
    session_or_provider: SessionProvider, user_id: int, payload: dict[str, Any] | None
) -> dict[str, Any] | None:
    """逐个 action_request 补全展示数据与合法性标记，返回新 payload 而不改动原对象。

    接受 Session（测试）或 SessionProvider（生产短会话）；数据库查询只在本次短会话内完成。
    """
    if not payload:
        # 没有 interrupt 时原样返回（含 None），调用方据此判断是否需要弹确认卡
        return payload
    with open_session(session_or_provider) as session:
        requests = []
        for req in payload.get("action_requests") or []:
            item = dict(req)
            args = item.get("args") or {}
            if item.get("name") == "add_fridge_item":
                # 新增库存必须有食材名，否则确认卡无目标可展示
                if not str(args.get("name") or "").strip():
                    item["missing_target"] = True
            if item.get("name") == "patch_profile":
                # 至少有一个非空字段才算真正要改档案，避免空补丁弹卡
                if not any(value is not None for value in args.values()):
                    item["missing_target"] = True
            if item.get("name") == "log_meal":
                # foods 允许模型以 JSON 字符串传入，先统一解析成列表
                foods = args.get("foods") or []
                if isinstance(foods, str):
                    try:
                        foods = json.loads(foods)
                    except json.JSONDecodeError:
                        foods = []
                if not foods:
                    item["missing_target"] = True
                else:
                    try:
                        # 服务端换算营养与过敏命中供确认卡预览，不入库
                        item["nutrition_preview"] = preview_log_meal(
                            session,
                            user_id,
                            foods,
                            str(args.get("meal_type") or "lunch"),
                        )
                    except Exception:  # noqa: BLE001
                        # 预览失败不阻断确认流程，前端仍可展示原始 foods
                        pass
            if item.get("name") in {"update_fridge_item", "delete_fridge_item"}:
                # 序号 vs id：写工具用真实 item_id，按 id 回查当前库存行
                item_id = args.get("item_id")
                current = None
                if item_id is not None:
                    try:
                        current = next(
                            (
                                row
                                for row in FridgeService(session).list_with_expiry(user_id=user_id)["items"]
                                if int(row["id"]) == int(item_id)
                            ),
                            None,
                        )
                    except (TypeError, ValueError):
                        # 模型可能填了 seq 或非法字符串，一律视为找不到目标
                        current = None
                if current:
                    item["current"] = current
                else:
                    item["missing_target"] = True
            if item.get("name") in {"clone_meal", "delete_meal"}:
                # 按 meal_id 回查归属当前用户的餐次，并只展示未删除的条目
                meal_id = args.get("meal_id")
                row = None
                if meal_id is not None:
                    try:
                        row = MealService(session).repo.get_by_id(int(meal_id), user_id=user_id)
                    except (TypeError, ValueError):
                        row = None
                if row is not None:
                    item["current"] = {
                        "meal_id": row.id,
                        "meal_type": row.meal_type,
                        "items": [{"name": it.name} for it in row.items if not it.is_deleted],
                    }
                else:
                    item["missing_target"] = True
            if item.get("name") == "save_meal_plan":
                # 方案卡参数过大时模型可能漏传 draft，尝试从缓存恢复最近一次生成的草稿
                draft = plan_draft(args.get("draft"))
                if not draft.get("days"):
                    recovered = last_plan_draft(user_id)
                    if recovered:
                        draft = recovered
                        # 回填 args 保证用户确认后落库的就是这份草稿
                        item["args"] = {**args, "draft": recovered}
                if not draft.get("days"):
                    item["missing_target"] = True
            if item.get("name") == "apply_replace_plan_item":
                # 换菜需要同时有可定位的计划条目和替换后的菜名
                plan_id = args.get("item_id")
                draft = args.get("draft")
                if isinstance(draft, str):
                    try:
                        draft = json.loads(draft)
                    except json.JSONDecodeError:
                        draft = {}
                current = None
                if plan_id is not None:
                    try:
                        # _owned_item 同时校验归属，防止跨用户读取计划项
                        plan_item, _plan = MealPlanService(session)._owned_item(user_id, int(plan_id))
                        current = {
                            "item_id": plan_item.id,
                            "day_index": plan_item.day_index,
                            "meal_type": plan_item.meal_type,
                            "dish_name": plan_item.dish_name,
                        }
                    except Exception:  # noqa: BLE001
                        current = None
                if current and isinstance(draft, dict) and draft.get("dish_name"):
                    item["current"] = current
                else:
                    item["missing_target"] = True
            requests.append(item)
        return {**payload, "action_requests": requests}
