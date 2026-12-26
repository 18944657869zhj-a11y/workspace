"""冰箱工具：库存查询、临期预警、增删改。

查询工具给模型返回的清单带从 1 开始的展示序号 seq，而改/删工具只认真实数据库 id；
update_fridge_item 需要先回查当前库存行再合并字段，避免部分更新抹掉未提及的属性。
写工具由上层 guard_write 包确认卡，确认前不会落库。
"""

from __future__ import annotations

from datetime import date

from langchain_core.tools import BaseTool, tool

from app.domain.fridge import DEFAULT_CATEGORY, DEFAULT_LOCATION
from app.infra.db import SessionProvider, open_session
from app.modules.fridge.schemas import FridgeItemIn
from app.modules.fridge.service import FridgeService
from app.tools.common import json_tool, with_seq


def fridge_tools(provider: SessionProvider, user_id: int) -> list[BaseTool]:
    @tool
    def fridge_alerts() -> str:
        """查询用户冰箱临期与过期预警，返回 JSON（alerts/count/counts）。"""
        with open_session(provider) as session:
            data = FridgeService(session).alerts(user_id=user_id)
        # 预警列表同样补展示用 seq，与 fridge_list 的序号保持一致
        data["alerts"] = with_seq(data.get("alerts") or [])
        return json_tool(data)

    @tool
    def fridge_list() -> str:
        """查询用户冰箱全部库存与临期状态。展示用 seq，改删用 id。"""
        with open_session(provider) as session:
            data = FridgeService(session).list_with_expiry(user_id=user_id)
        data["items"] = with_seq(data.get("items") or [])
        return json_tool(data)

    @tool
    def add_fridge_item(
        name: str,
        quantity: str = "1 份",
        location: str = DEFAULT_LOCATION,
        expiry_date: str | None = None,
        category: str = DEFAULT_CATEGORY,
        item_type: str = "ingredient",
    ) -> str:
        """向冰箱添加食材。写入前需用户确认。用户没说保质期时不要传 expiry_date。"""
        # 用户未提供保质期时保持 None，不臆造日期；ISO 字符串在此转成 date 对象
        payload = FridgeItemIn(
            name=name,
            quantity=quantity,
            location=location,  # type: ignore[arg-type]
            expiry_date=date.fromisoformat(expiry_date) if expiry_date else None,
            category=category,
            item_type=item_type,  # type: ignore[arg-type]
        )
        with open_session(provider) as session:
            data = FridgeService(session).add(payload, user_id=user_id)
        return json_tool(data)

    @tool
    def update_fridge_item(
        item_id: int,
        name: str | None = None,
        quantity: str | None = None,
        location: str | None = None,
        expiry_date: str | None = None,
        category: str | None = None,
        item_type: str | None = None,
    ) -> str:
        """按 fridge_list 返回的 id 更新一件冰箱物品。禁止把 seq 或件数当成 item_id。写入前需用户确认。"""
        with open_session(provider) as session:
            # 先按真实 id 回查现状，未传字段用当前值补齐，保证部分更新不覆盖其他属性
            items = FridgeService(session).list_with_expiry(user_id=user_id)["items"]
            current = next((row for row in items if int(row["id"]) == int(item_id)), None)
            if current is None:
                # 序号 vs id：模型误传 seq 时这里会找不到，直接返回失败而不写库
                return json_tool({"success": False, "message": "食材不存在"})
            payload = FridgeItemIn(
                name=name or current["name"],
                quantity=quantity or current["quantity"],
                location=location or current["location"],
                # 保质期未传时沿用原值，并兼容原值可能是 ISO 字符串
                expiry_date=(
                    date.fromisoformat(expiry_date)
                    if expiry_date
                    else (date.fromisoformat(current["expiry_date"]) if current.get("expiry_date") else None)
                ),
                category=category or current["category"],
                # 类型未传时沿用原值；这些内部字段不在更新参数里，但构造时必须原样带回
                item_type=item_type or current.get("item_type") or "ingredient",  # type: ignore[arg-type]
                alias=current.get("alias"),
                note=current.get("note"),
            )
            ok = FridgeService(session).update(item_id, payload, user_id=user_id)
        return json_tool({"success": ok, "item_id": item_id})

    @tool
    def delete_fridge_item(item_id: int) -> str:
        """按 fridge_list 返回的 id 移除一件冰箱食材。禁止把 seq 或件数当成 item_id。写入前需用户确认。"""
        with open_session(provider) as session:
            ok = FridgeService(session).delete(item_id, user_id=user_id)
        return json_tool({"success": ok})

    @tool
    def delete_fridge_items(item_ids: list[int]) -> str:
        """批量移除冰箱食材；任一件失败则全部恢复。仅供确认后的写流程调用。"""
        with open_session(provider) as session:
            ok = FridgeService(session).delete_many(item_ids, user_id=user_id)
        return json_tool({"success": ok})

    @tool
    def restore_fridge_item(item_id: int) -> str:
        """恢复刚被逻辑删除的冰箱食材。仅供写流程回滚。"""
        with open_session(provider) as session:
            ok = FridgeService(session).restore(item_id, user_id=user_id)
        return json_tool({"success": ok})

    # 最后两个是批量删除与回滚工具，不在 WRITE_TOOLS 中，不套 HITL 确认卡守卫
    return [
        fridge_alerts,
        fridge_list,
        add_fridge_item,
        update_fridge_item,
        delete_fridge_item,
        delete_fridge_items,
        restore_fridge_item,
    ]
