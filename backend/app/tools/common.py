"""助手工具共用：JSON 序列化、记餐预览、写工具确认卡包装。

guard_write 是写链路的入口守卫：为 WRITE_TOOLS 中每个动作名生成同名工具，
调用时先对账并 interrupt 弹确认卡，用户确认后才由 write_flow.run_write 调内层落库工具。
"""

from __future__ import annotations

import json
from typing import Annotated, Any

from langchain.tools import InjectedState
from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.modules.profile.service import ProfileService
from app.modules.recognize.schemas import ManualFoodItem
from app.modules.recognize.service import RecognizeService


def json_tool(data: Any) -> str:
    # ensure_ascii=False 保留中文便于模型读取，default=str 兜底 date 等非 JSON 原生类型
    return json.dumps(data, ensure_ascii=False, default=str)


def with_seq(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """给助手展示用的从 1 开始的序号；id 仍留给改删工具。"""
    return [{**row, "seq": index} for index, row in enumerate(rows, 1)]


def parse_foods(raw: list[dict[str, Any]] | str) -> list[ManualFoodItem]:
    # 模型可能把 foods 序列化成 JSON 字符串，先统一解析再逐项做 Pydantic 校验
    rows = json.loads(raw) if isinstance(raw, str) else raw
    return [ManualFoodItem.model_validate(item) for item in rows]


def preview_log_meal(
    session: Session,
    user_id: int,
    foods: list[dict[str, Any]] | str,
    meal_type: str = "lunch",
) -> dict[str, Any]:
    """服务端换算记餐营养，供确认卡展示，不入库。"""
    parsed = parse_foods(foods)
    result = RecognizeService.analyze_manual_meal(parsed, meal_type=meal_type)
    profile = ProfileService(session).get_profile(user_id)
    # 对照过敏原与忌口命中菜名，提前在确认卡上给出风险提示
    hits = [
        token
        for token in [*(profile.get("allergens") or []), *(profile.get("avoid_foods") or [])]
        if token and any(token in (food.name or "") for food in result.foods)
    ]
    return {
        "foods": [
            {
                "name": food.name,
                "weight_g": food.weight_g,
                "calories": getattr(food.nutrition, "calories", 0) or 0,
            }
            for food in result.foods
        ],
        "calories": getattr(result.summary, "calories", 0) or 0,
        "warnings": hits,
        "unmatched": list(result.unmatched_names or []),
    }


def guard_write(name: str) -> BaseTool:
    """同名写工具：先对账并 interrupt，确认后由 run_write 调内层落库工具。"""

    @tool(name)
    async def guarded(
        payload: str = "",
        state: Annotated[dict, InjectedState] = None,  # type: ignore[assignment]
    ) -> str:
        """修改用户数据。先核对真实对象并弹出确认卡，用户确认前不会入库。payload 可留空，以用户原话为准。"""
        # 从 contextvar 取当前图运行状态与工具集，合并注入的 state
        from app.agents.call_ctx import current_state, current_tools
        from app.agents.write_flow import invoke_guarded_write

        merged = {**current_state(), **(state or {})}
        # 模型有时把整理好的完整字段放进 payload，透传给写流程作为补充抽取文本。
        if str(payload or "").strip():
            merged["write_payload"] = str(payload).strip()
        # 真正的对账、interrupt 与确认后落库都交给 write_flow 统一处理
        return await invoke_guarded_write(name, merged, current_tools())

    # 打标记供工具目录/写流程区分受守卫工具与内层直接落库工具
    guarded.metadata = {"guarded": True}
    return guarded
