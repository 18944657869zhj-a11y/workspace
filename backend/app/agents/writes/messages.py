"""写链路消息与卡片协议：追问文案、成功文案、卡片构造与内部工具索引。"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool

from app.agents.writes.contract import WRITE_LABELS

# 信息不足时按专科给出可执行的补充提示，追问不会创建 checkpoint interrupt 或写业务表。
_ASK = {
    "fridge_status": "请告诉我要改哪一件冰箱食材，以及要添加、修改还是删除。",
    "meals": "请告诉我要记、复刻还是删除哪一餐；记餐时请带上每道菜的克重。",
    "profile": "请告诉我要改档案里的哪一项，以及改成什么。",
    "meal_plan": "请说明是生成方案、保存方案，还是替换某一餐。",
    "nutrition": "要保存营养周报的话，请直接说保存周报。",
}
# 这些动作没有各自差异化的结果文案，统一在工具返回后确认成功语义。
_SUCCESS_OK = {
    "patch_profile": "已按确认更新健康档案。",
    "save_meal_plan": "已按确认保存膳食方案。",
    "apply_replace_plan_item": "已按确认替换方案中的这一餐。",
    "save_weekly_report": "已按确认保存营养周报。",
}


def _tools(tools: list[BaseTool] | tuple[BaseTool, ...]) -> dict[str, BaseTool]:
    named: dict[str, BaseTool] = {}
    for tool in tools:
        # 确认后的提交必须绕过 guarded 外层，否则会再次 interrupt；这里只索引原始工具。
        if (tool.metadata or {}).get("guarded"):
            continue
        named[tool.name] = tool
    return named


def _ask(text: str) -> dict[str, Any]:
    # ask 与 card 使用不同返回形状，run_write 因而能在 interrupt 前结束本轮。
    return {"ask": text}


def _card(name: str, args: dict[str, Any]) -> dict[str, Any]:
    # 单动作是批量动作的特化，统一由 _cards 生成中断协议。
    return _cards(name, [args])


def _cards(name: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    # 每个待执行参数都生成独立 action_request，批量删除因而能逐项确认或编辑。
    requests = [
        {"name": name, "args": args, "description": WRITE_LABELS.get(name, name)}
        for args in rows
    ]
    payload = {
        # 顶层 name/args 供普通单动作提交使用，批量删除则从 interrupt.action_requests 读取完整列表。
        "name": name,
        "args": rows[0],
        "interrupt": {
            "action_requests": requests,
            "review_configs": [
                # 前端可批准、编辑或拒绝；真正的类型与字段约束仍在服务层和 validate_write_args。
                {"action_name": name, "allowed_decisions": ["approve", "edit", "reject"]}
                for _ in requests
            ],
        },
    }
    try:
        from app.agents.observability.events import is_debug, step
        from app.agents.observability.ledger import note_card
        from app.agents.observability.spans import annotate, span

        step("card", name=name, rows=len(rows))
        note_card(name, rows, debug=is_debug())
        with span("assistant.card", name=name, rows=len(rows)) as sp:
            annotate(sp, {"name": name, "rows": len(rows)})
    except Exception:  # noqa: BLE001
        pass
    return payload
