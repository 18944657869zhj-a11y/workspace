"""冰箱写准备：添加 / 删除 / 更新三类确认卡或追问。"""

from __future__ import annotations

from typing import Any

from app.agents.writes.extract import (
    LOCATIONS,
    _fridge_state_items,
    clean_add_name,
    fridge_delete_ask,
    fridge_quantity,
    infer_fridge_category,
    match_fridge_item,
    parse_expiry,
)
from app.agents.writes.messages import _ask, _card, _cards


async def prepare_add(ctx: dict[str, Any]) -> dict[str, Any]:
    extracted = ctx["extracted"]
    # 名称只来自本轮理解槽位，不再从原话或历史规则回看。
    name = clean_add_name(str(extracted.get("name") or ""))
    if not name:
        return _ask(str(extracted.get("ask") or "请告诉我要添加的食材名称。"))
    args = {
        "name": name,
        "quantity": fridge_quantity(extracted.get("quantity")),
        "location": extracted.get("location") if extracted.get("location") in LOCATIONS else "冷藏",
        "category": await infer_fridge_category(name, str(extracted.get("category") or "")),
    }
    expiry = str(extracted.get("expiry_date") or "")
    if expiry:
        args["expiry_date"] = parse_expiry(expiry) or expiry
    return _card("add_fridge_item", args)


def _delete_hits(fridge_items: list[dict[str, Any]], extracted: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    name = str(extracted.get("name") or "").strip()
    state = str(extracted.get("state") or "")
    count = extracted.get("count") if isinstance(extracted.get("count"), int) else None
    hits: list[dict[str, Any]] = []
    if name:
        hit = match_fridge_item(fridge_items, name)
        hits = [hit] if hit else [row for row in fridge_items if str(row.get("name") or "") == name]
    elif state in {"expired", "expiring"}:
        hits = _fridge_state_items(fridge_items, state)
    if count and hits and count != len(hits):
        return [], fridge_delete_ask(fridge_items, f"你说的是 {count} 件，和当前对上的数量不一致。")
    if not hits:
        return [], "没有找到要删的食材。"
    return hits, ""


async def prepare_delete(ctx: dict[str, Any]) -> dict[str, Any]:
    fridge_items, extracted = ctx["fridge_items"], ctx["extracted"]
    hits, reason = _delete_hits(fridge_items, extracted)
    if not hits:
        asked = _ask(reason or fridge_delete_ask(fridge_items, "没有找到要删的食材。"))
        asked["draft"] = {"action": "delete_fridge_item", "item_ids": []}
        return asked
    return _cards("delete_fridge_item", [{"item_id": int(row["id"])} for row in hits])


async def prepare_update(ctx: dict[str, Any]) -> dict[str, Any]:
    extracted = ctx["extracted"]
    fridge_items = ctx["fridge_items"]
    current = match_fridge_item(fridge_items, str(extracted.get("name") or ""))
    if current is None:
        return _ask("没有找到对应食材，请告诉我冰箱里的具体名称。")
    args = {"item_id": int(current["id"])}
    if extracted.get("name") and extracted["name"] != current["name"]:
        args["name"] = extracted["name"]
    if extracted.get("quantity"):
        args["quantity"] = fridge_quantity(extracted["quantity"])
    if extracted.get("location") in LOCATIONS:
        args["location"] = extracted["location"]
    if extracted.get("category"):
        args["category"] = await infer_fridge_category(
            str(extracted.get("name") or current.get("name") or ""),
            str(extracted.get("category") or ""),
        )
    expiry = str(extracted.get("expiry_date") or "")
    if expiry:
        args["expiry_date"] = parse_expiry(expiry) or expiry
    if len(args) == 1:
        return _ask("请告诉我要改这件食材的数量、位置还是到期日。")
    return _card("update_fridge_item", args)
