"""冰箱写准备：添加 / 删除 / 更新三类确认卡或追问。"""

from __future__ import annotations

from typing import Any

from app.agents.writes.extract import (
    LOCATIONS,
    clean_add_name,
    fridge_add_name,
    fridge_delete_ask,
    fridge_delete_state,
    fridge_quantity,
    infer_fridge_category,
    llm_extract,
    match_fridge_item,
    merge_extract,
    named_fridge_items,
    parse_expiry,
    resolve_fridge_delete,
)
from app.agents.writes.messages import _ask, _card, _cards
from app.agents.writes.policy import fridge_delete_followup


async def prepare_add(ctx: dict[str, Any]) -> dict[str, Any]:
    extracted, text = ctx["extracted"], ctx["text"]
    # 当前抽取名称优先，名称缺失时再看多轮文本中的“有牛奶吗”等上下文。
    name = clean_add_name(str(extracted.get("name") or "")) or fridge_add_name(text)
    if not name:
        return _ask("请告诉我要添加的食材名称。")
    args = {
        "name": name,
        # 数量、位置和分类都只是待确认默认值，原始添加工具尚未执行。
        "quantity": fridge_quantity(extracted.get("quantity")),
        "location": extracted.get("location") if extracted.get("location") in LOCATIONS else "冷藏",
        "category": await infer_fridge_category(name, str(extracted.get("category") or "")),
    }
    if extracted.get("expiry_date"):
        args["expiry_date"] = extracted["expiry_date"]
    # 到此只生成确认卡，用户 approve/edit 后才由 run_write 落库。
    return _card("add_fridge_item", args)


async def prepare_delete(ctx: dict[str, Any]) -> dict[str, Any]:
    intent, text, current = ctx["intent"], ctx["text"], ctx["current"]
    named, draft = ctx["named"], ctx["draft"]
    fridge_items, catalog, extracted = ctx["fridge_items"], ctx["catalog"], ctx["extracted"]
    draft_ids = []
    if isinstance(draft, dict) and draft.get("action") == "delete_fridge_item":
        # 只继承同动作的数字 id，草稿中的名称、页面序号或件数不能直接充当主键。
        draft_ids = [int(item_id) for item_id in draft.get("item_ids") or [] if str(item_id).isdigit()]
    # bare 表示“删掉/刚才那个”之类无新对象线索的跟进，只有这种情况才复用旧候选 id。
    bare = fridge_delete_followup(current) and not named_fridge_items(fridge_items, current) and not fridge_delete_state(current)
    hits, reason = resolve_fridge_delete(
        fridge_items,
        text,
        draft_ids=draft_ids if bare else None,
    )
    # 规则对不上且用户没给可解析名称/状态时，才让 LLM 从实时目录补语义字段。
    if not hits and not fridge_delete_state(text) and not named_fridge_items(fridge_items, text):
        extracted = merge_extract(extracted, await llm_extract(intent, text, catalog))
        hits, reason = resolve_fridge_delete(
            fridge_items,
            text,
            state=str(extracted.get("state") or ""),
            count=extracted.get("count") if isinstance(extracted.get("count"), int) else None,
            draft_ids=draft_ids if bare else None,
        )
        if not hits and extracted.get("name"):
            # 最后一级只把模型补出的名称重新交给同一套实时匹配，不直接采用模型 id。
            hits, reason = resolve_fridge_delete(fridge_items, str(extracted.get("name") or ""))
    if not hits:
        asked = _ask(reason or fridge_delete_ask(fridge_items, "没有找到要删的食材。"))
        # 追问草稿只保存已有候选线索，下一次仍需和实时库存对账。
        asked["draft"] = {"action": "delete_fridge_item", "item_ids": draft_ids}
        return asked
    # 每个命中行生成独立请求；参数使用数据库 id，绝不把 seq、count 或名称当删除主键。
    return _cards("delete_fridge_item", [{"item_id": int(row["id"])} for row in hits])


async def prepare_update(ctx: dict[str, Any]) -> dict[str, Any]:
    intent, text, catalog, extracted = ctx["intent"], ctx["text"], ctx["catalog"], ctx["extracted"]
    fridge_items = ctx["fridge_items"]
    # 更新必须先唯一定位当前库存行，歧义时补抽取一次，再不行就追问。
    current = match_fridge_item(fridge_items, text, str(extracted.get("name") or ""))
    if current is None:
        extracted = merge_extract(extracted, await llm_extract(intent, text, catalog))
        current = match_fridge_item(fridge_items, text, str(extracted.get("name") or ""))
    if current is None:
        return _ask("没有找到对应食材，请告诉我冰箱里的具体名称。")
    # 真实 id 是更新卡的不可省略字段，其余字段只在用户实际要改时加入。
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
    expiry = extracted.get("expiry_date") or parse_expiry(text)
    if expiry:
        args["expiry_date"] = expiry
    # 只有 item_id 说明没有任何修改内容，空更新不应弹卡或调用业务层。
    if len(args) == 1:
        return _ask("请告诉我要改这件食材的数量、位置还是到期日。")
    return _card("update_fridge_item", args)
