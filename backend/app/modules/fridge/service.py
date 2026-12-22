"""冰箱业务：临期判定、拍照入库、临期预警。

业务判断集中在此层（expiry 分档、批量删除的原子回滚、菜谱库存文本拼装），
数据访问交给 FridgeRepository；拍照识别只产草稿，用户确认前绝不写库。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.modules.fridge.vision import recognize_fridge_drafts
from app.modules.fridge.repository import FridgeRepository, to_dict
from app.modules.fridge.schemas import FridgeItemIn


class FridgeService:
    def __init__(self, session: Session) -> None:
        self.repo = FridgeRepository(session)

    @staticmethod
    def expiry(expiry_date: str | date | None) -> dict[str, Any]:
        """按剩余天数给出状态，前端据此上色。"""
        # 无保质期返回 unknown，不参与临期排序的最前位置
        if expiry_date is None:
            return {"days_left": None, "state": "unknown"}
        expiry = expiry_date if isinstance(expiry_date, date) else date.fromisoformat(expiry_date)
        days = (expiry - date.today()).days
        # 分档：过期 <0、临期 ≤2 天、即将到期 ≤5 天、其余新鲜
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
        # 有日期的在前且按剩余天数升序，unknown 排最后（days_left is None 为 True）
        items.sort(key=lambda x: (x["days_left"] is None, x["days_left"] or 0))
        counts = {
            s: sum(1 for i in items if i["state"] == s)
            for s in ("expired", "expiring", "soon", "fresh", "unknown")
        }
        return {"items": items, "counts": counts}

    def alerts(self, user_id: int) -> dict[str, Any]:
        """仅返回已过期与临期（≤2天）预警项。"""
        data = self.list_with_expiry(user_id=user_id)
        # 预警口径含 expired / expiring / soon，counts 仍给全量分档统计
        urgent = [i for i in data["items"] if i["state"] in ("expired", "expiring", "soon")]
        return {"alerts": urgent, "count": len(urgent), "counts": data["counts"]}

    def add(self, payload: FridgeItemIn, user_id: int | None = None) -> dict[str, Any]:
        # model_dump 交给仓储写入，返回体用 mode="json" 保证 date 能序列化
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

    def delete_many(self, item_ids: list[int], user_id: int | None = None) -> bool:
        # 先校验所有 id 都存在且未删，避免部分删除
        ids = [int(item_id) for item_id in item_ids]
        live = {int(row["id"]) for row in self.list_with_expiry(user_id=user_id)["items"]}
        if not ids or any(item_id not in live for item_id in ids):
            return False
        deleted = self.repo.soft_delete_many(ids, user_id=user_id)
        # 影响行数不符时回滚整批，保证批量删除原子性
        if deleted != len(ids):
            self.repo.restore_many(ids, user_id=user_id)
            return False
        return True

    def restore(self, item_id: int, user_id: int | None = None) -> bool:
        return self.repo.restore_many([item_id], user_id=user_id) > 0

    def names(self, user_id: int | None = None) -> list[str]:
        """当前冰箱里的食材名，供厨房助手优先选用。"""
        # 只取 ingredient，剩菜(leftover)不参与菜谱推荐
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
        # 临期食材天数下限取 0，避免显示负数
        urgent = [f"{i['name']}（剩 {max(i['days_left'], 0)} 天）" for i in items if i["state"] == "expiring"]
        expired = [i["name"] for i in items if i["state"] == "expired"]
        unknown = [i["name"] for i in items if i["state"] == "unknown"]
        lines = []
        if urgent:
            lines.append("临期，优先用掉：" + "、".join(urgent))
        if soon:
            lines.append("即将到期：" + "、".join(soon))
        if fresh:
            lines.append("常备：" + "、".join(fresh))
        if unknown:
            lines.append("未标注保质期：" + "、".join(unknown))
        if expired:
            # 过期食材明确禁止进入菜谱
            lines.append("已过期，不要出现在菜里：" + "、".join(expired))
        return "\n".join(lines)

    def batch_delete(self, item_ids: list[int], user_id: int | None = None) -> int:
        return self.repo.soft_delete_many(item_ids, user_id=user_id)
