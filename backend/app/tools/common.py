"""助手工具共用：JSON 序列化、记餐预览、写工具确认卡包装。"""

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
    return json.dumps(data, ensure_ascii=False, default=str)


def with_seq(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """给助手展示用的从 1 开始的序号；id 仍留给改删工具。"""
    return [{**row, "seq": index} for index, row in enumerate(rows, 1)]


def parse_foods(raw: list[dict[str, Any]] | str) -> list[ManualFoodItem]:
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
        from app.agents.call_ctx import current_state, current_tools
        from app.agents.write_flow import invoke_guarded_write

        merged = {**current_state(), **(state or {})}
        return await invoke_guarded_write(name, merged, current_tools())

    guarded.metadata = {"guarded": True}
    return guarded
