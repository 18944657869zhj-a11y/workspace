"""冰箱拍照：只返回可编辑草稿，确认前不写库。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.common.exceptions import AppException
from app.llm.json import invoke_vision_json

_SYSTEM = (
    "你是居家冰箱库存助手。识别图片中的食材或剩菜熟食，item_type 分别为 ingredient/leftover。"
    "填写名称、数量、存放方式（冷藏/冷冻/常温）、分类（谷薯/蔬果/肉蛋/豆奶/剩菜/其他）。"
    "只有图片明确显示生产日期或到期日时才填写 production_date/expiry_date（YYYY-MM-DD），"
    "看不到就填 null。存放方式、分类和保质天数可以给出合理建议，并把估计字段名加入 estimated_fields；"
    "无法估计的保质天数填 null，不要编造。"
    '只输出 JSON：{"items": [{"name": "番茄", "quantity": "3个", "item_type": "ingredient", '
    '"location": "冷藏", "category": "蔬果", "production_date": null, '
    '"expiry_date": null, "shelf_life_days": 5, "estimated_fields": '
    '["location", "category", "shelf_life_days"]}]}'
)


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def recognize_fridge_drafts(image_bytes: bytes) -> dict[str, Any]:
    try:
        data = invoke_vision_json(
            _SYSTEM,
            "识别图中库存物品，返回供用户核对的草稿，不要假设已经入库。",
            image_bytes,
            feature="fridge",
        )
    except Exception as exc:  # noqa: BLE001
        raise AppException(f"冰箱拍照识别失败：{exc}", code=50000, status_code=500) from exc

    drafts: list[dict[str, Any]] = []
    for raw in data.get("items") or []:
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        try:
            days = int(raw["shelf_life_days"]) if raw.get("shelf_life_days") is not None else None
        except (TypeError, ValueError):
            days = None
        days = max(1, min(days, 3650)) if days is not None else None
        loc = str(raw.get("location") or "冷藏")
        if loc not in ("冷藏", "冷冻", "常温"):
            loc = "冷藏"
        item_type = "leftover" if raw.get("item_type") == "leftover" else "ingredient"
        cat = str(raw.get("category") or "其他")
        if item_type == "leftover":
            cat = "剩菜"
        elif cat in ("蔬菜", "水果"):
            cat = "蔬果"
        elif cat not in ("谷薯", "蔬果", "肉蛋", "豆奶", "其他"):
            cat = "其他"
        production = _parse_date(raw.get("production_date"))
        expiry = _parse_date(raw.get("expiry_date"))
        if expiry is None and days is not None:
            expiry = (production or date.today()) + timedelta(days=days)
        estimated = raw.get("estimated_fields")
        if not isinstance(estimated, list):
            estimated = [
                key for key in ("location", "category", "shelf_life_days")
                if raw.get(key) is not None
            ]
        drafts.append({
            "name": name[:50],
            "quantity": str(raw.get("quantity") or "1 份")[:30],
            "location": loc,
            "category": cat,
            "item_type": item_type,
            "alias": str(raw.get("alias") or "")[:50],
            "note": str(raw.get("note") or "")[:200],
            "production_date": production.isoformat() if production else None,
            "shelf_life_days": days,
            "expiry_date": expiry.isoformat() if expiry else None,
            "estimated_fields": estimated,
        })
    return {"items": drafts, "count": len(drafts)}
