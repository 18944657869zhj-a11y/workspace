"""冰箱业务：临期判定、拍照入库、临期预警与清库存菜谱编排。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.domain.nutrition import GUIDE, mock_recipes
from app.llm.json import invoke_json, invoke_vision_json
from app.modules.fridge.repository import FridgeRepository, to_dict
from app.modules.fridge.schemas import FridgeItemIn


class FridgeService:
    def __init__(self, session: Session) -> None:
        self.repo = FridgeRepository(session)

    @staticmethod
    def expiry(expiry_date: str) -> dict[str, Any]:
        """按剩余天数给出状态，前端据此上色。"""
        days = (date.fromisoformat(expiry_date) - date.today()).days
        if days < 0:
            state = "expired"
        elif days <= 2:
            state = "expiring"
        elif days <= 5:
            state = "soon"
        else:
            state = "fresh"
        return {"days_left": days, "state": state}

    def list_with_expiry(self, user_id: int | None = None) -> dict[str, Any]:
        """按临期程度升序返回，并统计各状态数量。"""
        items = [
            {**to_dict(r), **self.expiry(r.expiry_date.isoformat())}
            for r in self.repo.list_active(user_id=user_id)
        ]
        items.sort(key=lambda x: x["days_left"])
        counts = {
            s: sum(1 for i in items if i["state"] == s)
            for s in ("expired", "expiring", "soon", "fresh")
        }
        return {"items": items, "counts": counts}

    def alerts(self, user_id: int) -> dict[str, Any]:
        """仅返回已过期与临期（≤2天）预警项。"""
        data = self.list_with_expiry(user_id=user_id)
        urgent = [i for i in data["items"] if i["state"] in ("expired", "expiring", "soon")]
        return {"alerts": urgent, "count": len(urgent), "counts": data["counts"]}

    def add(self, payload: FridgeItemIn, user_id: int | None = None) -> dict[str, Any]:
        item_id = self.repo.create(
            name=payload.name,
            quantity=payload.quantity,
            location=payload.location,
            category=payload.category,
            expiry_date=date.fromisoformat(payload.expiry_date),
            user_id=user_id,
        )
        return {**payload.model_dump(), "id": item_id, "added_at": date.today().isoformat()}

    def recognize_and_add(self, image_bytes: bytes, user_id: int) -> dict[str, Any]:
        """拍照识别冰箱/购物袋里的食材，自动估算存放位置与保质期并入库。"""
        try:
            data = invoke_vision_json(
                "你是居家食材管理助手。识别图片中的可食用食材，估算数量、存放方式（冷藏/冷冻/常温）、"
                "分类（谷薯/蔬果/肉蛋/豆奶/其他）及建议保质天数。"
                '只输出 JSON：{"items": [{"name": "番茄", "quantity": "3个", "location": "冷藏", "category": "蔬果", "shelf_life_days": 5}]}',
                "识别图中食材并给出保质期建议。",
                image_bytes,
            )
        except Exception as exc:  # noqa: BLE001
            raise AppException(f"冰箱拍照识别失败：{exc}", code=50000, status_code=500) from exc

        added: list[dict[str, Any]] = []
        for raw in data.get("items") or []:
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            days = max(1, min(int(raw.get("shelf_life_days") or 5), 365))
            loc = str(raw.get("location") or "冷藏")
            if loc not in ("冷藏", "冷冻", "常温"):
                loc = "冷藏"
            cat = str(raw.get("category") or "其他")
            if cat not in ("谷薯", "蔬果", "肉蛋", "豆奶", "其他"):
                cat = "其他"
            exp = (date.today() + timedelta(days=days)).isoformat()
            item_in = FridgeItemIn(
                name=name[:50],
                quantity=str(raw.get("quantity") or "1 份")[:30],
                location=loc,
                category=cat,
                expiry_date=exp,
            )
            added.append(self.add(item_in, user_id=user_id))
        return {"added": added, "count": len(added)}

    def delete(self, item_id: int, user_id: int | None = None) -> bool:
        return self.repo.soft_delete(item_id, user_id=user_id) > 0

    def names(self, user_id: int | None = None) -> list[str]:
        """当前冰箱里的食材名，供厨房助手优先选用。"""
        return [r.name for r in self.repo.list_active(user_id=user_id)]

    def clear_stock_recipes(self, user_id: int | None = None) -> dict[str, Any]:
        """基于临期食材生成清库存菜谱；无临期食材时直接返回空结果。"""
        items = [to_dict(r) for r in self.repo.list_active(user_id=user_id)]
        urgent = [
            i["name"]
            for i in items
            if self.expiry(i["expiry_date"])["state"] in ("expired", "expiring", "soon")
        ]
        if not urgent:
            return {"recipes": [], "tip": "冰箱里暂时没有临期食材，继续保持！", "source": "empty"}

        urgent_text = "、".join(urgent)
        try:
            data = invoke_json(
                "你是营养师和厨师。" + GUIDE
                + "根据用户冰箱里快过期的食材生成 2 道清库存菜谱。只输出 JSON："
                + '{"recipes": [{"name": "...", "calories": 0, "time_min": 0, "difficulty": "...", '
                + '"ingredients": [{"name": "...", "amount": "..."}], "steps": ["..."]}], '
                + '"tip": "一句清库存建议"}',
                f"快过期的食材（优先消耗）：{urgent_text}。"
                f"冰箱里还有：{'、'.join(i['name'] for i in items)}。",
            )
            return {**data, "urgent": urgent, "source": "llm"}
        except Exception as exc:  # noqa: BLE001
            mock = mock_recipes("dinner")
            mock["tip"] = f"AI 暂不可用（{exc}），这是示例菜谱；请优先消耗：{urgent_text}"
            return {**mock, "urgent": urgent}
