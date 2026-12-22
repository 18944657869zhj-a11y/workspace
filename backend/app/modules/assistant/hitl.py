"""确认卡补全：把当前库存、餐次、营养预览填进 interrupt payload。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.tools.common import preview_log_meal
from app.tools.draft import last_plan_draft
from app.modules.fridge.service import FridgeService
from app.modules.meal_plan.service import MealPlanService
from app.modules.meals.service import MealService


def plan_draft(raw: Any) -> dict[str, Any]:
    draft = raw
    if isinstance(draft, str):
        try:
            draft = json.loads(draft)
        except json.JSONDecodeError:
            draft = {}
    return draft if isinstance(draft, dict) else {}


def enrich_interrupt(session: Session, user_id: int, payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not payload:
        return payload
    requests = []
    for req in payload.get("action_requests") or []:
        item = dict(req)
        args = item.get("args") or {}
        if item.get("name") == "add_fridge_item":
            if not str(args.get("name") or "").strip():
                item["missing_target"] = True
        if item.get("name") == "patch_profile":
            if not any(value is not None for value in args.values()):
                item["missing_target"] = True
        if item.get("name") == "log_meal":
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
                    item["nutrition_preview"] = preview_log_meal(
                        session,
                        user_id,
                        foods,
                        str(args.get("meal_type") or "lunch"),
                    )
                except Exception:  # noqa: BLE001
                    pass
        if item.get("name") in {"update_fridge_item", "delete_fridge_item"}:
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
                    current = None
            if current:
                item["current"] = current
            else:
                item["missing_target"] = True
        if item.get("name") in {"clone_meal", "delete_meal"}:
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
            draft = plan_draft(args.get("draft"))
            if not draft.get("days"):
                recovered = last_plan_draft(user_id)
                if recovered:
                    draft = recovered
                    item["args"] = {**args, "draft": recovered}
            if not draft.get("days"):
                item["missing_target"] = True
        if item.get("name") == "apply_replace_plan_item":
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
