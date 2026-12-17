"""冰箱业务：临期判定、拍照入库、临期预警与清库存菜谱编排。"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.ai.fridge import recognize_fridge_drafts
from app.modules.fridge.repository import FridgeRepository, to_dict
from app.modules.fridge.schemas import FridgeItemIn


class FridgeService:
    def __init__(self, session: Session) -> None:
        self.repo = FridgeRepository(session)

    @staticmethod
    def expiry(expiry_date: str | date | None) -> dict[str, Any]:
        """按剩余天数给出状态，前端据此上色。"""
        if expiry_date is None:
            return {"days_left": None, "state": "unknown"}
        expiry = expiry_date if isinstance(expiry_date, date) else date.fromisoformat(expiry_date)
        days = (expiry - date.today()).days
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
            {**to_dict(r), **self.expiry(r.expiry_date)}
            for r in self.repo.list_active(user_id=user_id)
        ]
        items.sort(key=lambda x: (x["days_left"] is None, x["days_left"] or 0))
        counts = {
            s: sum(1 for i in items if i["state"] == s)
            for s in ("expired", "expiring", "soon", "fresh", "unknown")
        }
        return {"items": items, "counts": counts}

    def alerts(self, user_id: int) -> dict[str, Any]:
        """仅返回已过期与临期（≤2天）预警项。"""
        data = self.list_with_expiry(user_id=user_id)
        urgent = [i for i in data["items"] if i["state"] in ("expired", "expiring", "soon")]
        return {"alerts": urgent, "count": len(urgent), "counts": data["counts"]}

    def add(self, payload: FridgeItemIn, user_id: int | None = None) -> dict[str, Any]:
        item_id = self.repo.create(
            **payload.model_dump(),
            user_id=user_id,
        )
        return {
            **payload.model_dump(mode="json"),
            "id": item_id,
            "added_at": date.today().isoformat(),
        }

    def add_batch(self, items: list[FridgeItemIn], user_id: int | None = None) -> dict[str, Any]:
        """用户确认草稿后才批量写入。"""
        added = [self.add(item, user_id=user_id) for item in items]
        return {"added": added, "count": len(added)}

    def update(self, item_id: int, payload: FridgeItemIn, user_id: int | None = None) -> bool:
        return self.repo.update(item_id, payload.model_dump(), user_id=user_id) > 0

    def recognize(self, image_bytes: bytes, user_id: int) -> dict[str, Any]:
        """只生成可编辑草稿，确认前不写数据库。"""
        return recognize_fridge_drafts(image_bytes)

    def delete(self, item_id: int, user_id: int | None = None) -> bool:
        return self.repo.soft_delete(item_id, user_id=user_id) > 0

    def names(self, user_id: int | None = None) -> list[str]:
        """当前冰箱里的食材名，供厨房助手优先选用。"""
        return [
            r.name for r in self.repo.list_active(user_id=user_id)
            if getattr(r, "item_type", "ingredient") == "ingredient"
        ]

    def recipe_stock_text(self, user_id: int) -> str:
        """冰箱食材按临期程度分档，供菜谱提示词使用。"""
        items = self.list_with_expiry(user_id=user_id)["items"]
        if not items:
            return "（冰箱没记录食材，按营养需求和家常口味自行搭配）"
        fresh = [i["name"] for i in items if i["state"] == "fresh"]
        soon = [i["name"] for i in items if i["state"] == "soon"]
        urgent = [f"{i['name']}（剩 {max(i['days_left'], 0)} 天）" for i in items if i["state"] == "expiring"]
        expired = [i["name"] for i in items if i["state"] == "expired"]
        lines = []
        if urgent:
            lines.append("临期，优先用掉：" + "、".join(urgent))
        if soon:
            lines.append("即将到期：" + "、".join(soon))
        if fresh:
            lines.append("常备：" + "、".join(fresh))
        if expired:
            lines.append("已过期，不要出现在菜里：" + "、".join(expired))
        return "\n".join(lines)

    def batch_delete(self, item_ids: list[int], user_id: int | None = None) -> int:
        return self.repo.soft_delete_many(item_ids, user_id=user_id)

    def clear_stock_recipes(self, user_id: int) -> dict[str, Any]:
        """临期食材名交给统一菜谱入口，不再另写一套 prompt。"""
        from app.ai.recipe import suggest_recipes_sync
        from app.modules.kitchen.recipe_context import build_recipe_context

        items = [
            to_dict(r) for r in self.repo.list_active(user_id=user_id)
            if getattr(r, "item_type", "ingredient") == "ingredient"
        ]
        urgent = [
            i["name"]
            for i in items
            if self.expiry(i["expiry_date"])["state"] in ("expired", "expiring", "soon")
        ]
        if not urgent:
            return {"recipes": [], "tip": "冰箱里暂时没有临期食材，继续保持！", "source": "empty", "text": ""}
        ingredients = "、".join(urgent)
        ctx = build_recipe_context(
            self.repo.session, user_id, meal_type="dinner", ingredients=ingredients
        )
        data = suggest_recipes_sync(
            user_id=user_id,
            meal_type="dinner",
            people_count=2,
            ingredients=ingredients,
            dishes=2,
            ctx=ctx,
        )
        return {**data, "urgent": urgent}
