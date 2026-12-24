"""冰箱拍照：只返回可编辑草稿，确认前不写库。

视觉模型输出 JSON 后由本模块做归一化与白名单收敛（存放方式、分类、保质天数区间），
并把模型自认的估计字段 estimated_fields 一并返回，供前端在确认卡上标注「可修改」。
_SYSTEM 为专科提示词，保持原样不改。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.common.exceptions import AppException
from app.domain.fridge import (
    DEFAULT_CATEGORY,
    DEFAULT_LOCATION,
    FRIDGE_CATEGORIES,
    LOCATIONS,
    normalize_fridge_category,
)
from app.llm.json import invoke_vision_json

_SYSTEM = (
    "你是居家冰箱库存助手。识别图片中的食材或剩菜熟食，item_type 分别为 ingredient/leftover。"
    f"填写名称、数量、存放方式（{'/'.join(LOCATIONS)}）、分类（{'/'.join(FRIDGE_CATEGORIES)}）。"
    "只有图片明确显示生产日期或到期日时才填写 production_date/expiry_date（YYYY-MM-DD），"
    "看不到就填 null。存放方式、分类和保质天数可以给出合理建议，并把估计字段名加入 estimated_fields；"
    "无法估计的保质天数填 null，不要编造。"
    '只输出 JSON：{"items": [{"name": "番茄", "quantity": "3个", "item_type": "ingredient", '
    '"location": "冷藏", "category": "蔬果", "production_date": null, '
    '"expiry_date": null, "shelf_life_days": 5, "estimated_fields": '
    '["location", "category", "shelf_life_days"]}]}'
)


def _parse_date(value: Any) -> date | None:
    # 模型可能返回 null、空串或非法日期，统一退化成 None 而不是让草稿失败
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
        # 空名称条目直接丢弃，不进草稿
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        try:
            days = int(raw["shelf_life_days"]) if raw.get("shelf_life_days") is not None else None
        except (TypeError, ValueError):
            days = None
        # 保质天数夹到 1~3650，与 FridgeItemIn 的约束保持一致
        days = max(1, min(days, 3650)) if days is not None else None
        loc = str(raw.get("location") or DEFAULT_LOCATION)
        # 存放位置不在白名单内时回落「冷藏」
        if loc not in LOCATIONS:
            loc = DEFAULT_LOCATION
        item_type = "leftover" if raw.get("item_type") == "leftover" else "ingredient"
        # 分类归一：剩菜强制「剩菜」，蔬菜/水果合并「蔬果」，其余非法值归「其他」
        cat = normalize_fridge_category(raw.get("category") or DEFAULT_CATEGORY, item_type)
        production = _parse_date(raw.get("production_date"))
        expiry = _parse_date(raw.get("expiry_date"))
        # 未识别出到期日但有保质天数时，按生产日期（或今天）推算到期日
        if expiry is None and days is not None:
            expiry = (production or date.today()) + timedelta(days=days)
        estimated = raw.get("estimated_fields")
        if not isinstance(estimated, list):
            # 模型没给 estimated_fields 时，按哪些字段非空反推估计项
            estimated = [
                key for key in ("location", "category", "shelf_life_days")
                if raw.get(key) is not None
            ]
        # 各文本字段截断到与数据库列一致的长度上限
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
