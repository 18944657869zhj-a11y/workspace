"""冰箱工具：库存查询、临期预警、增删改。"""

from __future__ import annotations

from datetime import date

from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.modules.fridge.schemas import FridgeItemIn
from app.modules.fridge.service import FridgeService
from app.tools.common import json_tool, with_seq


def fridge_tools(session: Session, user_id: int) -> list[BaseTool]:
    @tool
    def fridge_alerts() -> str:
        """查询用户冰箱临期与过期预警，返回 JSON（alerts/count/counts）。"""
        data = FridgeService(session).alerts(user_id=user_id)
        data["alerts"] = with_seq(data.get("alerts") or [])
        return json_tool(data)

    @tool
    def fridge_list() -> str:
        """查询用户冰箱全部库存与临期状态。展示用 seq，改删用 id。"""
        data = FridgeService(session).list_with_expiry(user_id=user_id)
        data["items"] = with_seq(data.get("items") or [])
        return json_tool(data)

    @tool
    def add_fridge_item(
        name: str,
        quantity: str = "1 份",
        location: str = "冷藏",
        expiry_date: str | None = None,
        category: str = "其他",
    ) -> str:
        """向冰箱添加食材。写入前需用户确认。用户没说保质期时不要传 expiry_date。"""
        payload = FridgeItemIn(
            name=name,
            quantity=quantity,
            location=location,  # type: ignore[arg-type]
            expiry_date=date.fromisoformat(expiry_date) if expiry_date else None,
            category=category,
        )
        return json_tool(FridgeService(session).add(payload, user_id=user_id))

    @tool
    def update_fridge_item(
        item_id: int,
        name: str | None = None,
        quantity: str | None = None,
        location: str | None = None,
        expiry_date: str | None = None,
        category: str | None = None,
    ) -> str:
        """按 fridge_list 返回的 id 更新一件冰箱物品。禁止把 seq 或件数当成 item_id。写入前需用户确认。"""
        items = FridgeService(session).list_with_expiry(user_id=user_id)["items"]
        current = next((row for row in items if int(row["id"]) == int(item_id)), None)
        if current is None:
            return json_tool({"success": False, "message": "食材不存在"})
        payload = FridgeItemIn(
            name=name or current["name"],
            quantity=quantity or current["quantity"],
            location=location or current["location"],
            expiry_date=(
                date.fromisoformat(expiry_date)
                if expiry_date
                else (date.fromisoformat(current["expiry_date"]) if current.get("expiry_date") else None)
            ),
            category=category or current["category"],
            item_type=current.get("item_type") or "ingredient",
            alias=current.get("alias"),
            note=current.get("note"),
        )
        ok = FridgeService(session).update(item_id, payload, user_id=user_id)
        return json_tool({"success": ok, "item_id": item_id})

    @tool
    def delete_fridge_item(item_id: int) -> str:
        """按 fridge_list 返回的 id 移除一件冰箱食材。禁止把 seq 或件数当成 item_id。写入前需用户确认。"""
        return json_tool({"success": FridgeService(session).delete(item_id, user_id=user_id)})

    @tool
    def delete_fridge_items(item_ids: list[int]) -> str:
        """批量移除冰箱食材；任一件失败则全部恢复。仅供确认后的写流程调用。"""
        return json_tool({"success": FridgeService(session).delete_many(item_ids, user_id=user_id)})

    @tool
    def restore_fridge_item(item_id: int) -> str:
        """恢复刚被逻辑删除的冰箱食材。仅供写流程回滚。"""
        return json_tool({"success": FridgeService(session).restore(item_id, user_id=user_id)})

    return [
        fridge_alerts,
        fridge_list,
        add_fridge_item,
        update_fridge_item,
        delete_fridge_item,
        delete_fridge_items,
        restore_fridge_item,
    ]
