"""档案工具：读取与修改健康档案。

get_profile 只读；patch_profile 支持整列覆盖与 _add/_remove 增量两类写法，
由 ProfileService 先合并当前档案再保存，并由上层 guard_write 包确认卡，确认前不落库。
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from app.infra.db import SessionProvider, open_session
from app.modules.assistant.memory_ops import profile_with_live_avoids
from app.modules.profile.service import ProfileService
from app.tools.common import json_tool


def profile_tools(provider: SessionProvider, user_id: int) -> list[BaseTool]:
    @tool
    def get_profile() -> str:
        """读取当前用户健康档案与每日营养目标。"""
        with open_session(provider) as session:
            data = profile_with_live_avoids(session, user_id, ProfileService(session).get_profile(user_id))
        return json_tool(data)

    @tool
    def patch_profile(
        nickname: str | None = None,
        gender: str | None = None,
        age: int | None = None,
        height_cm: float | None = None,
        weight_kg: float | None = None,
        activity_level: str | None = None,
        goal: str | None = None,
        allergens: list[str] | None = None,
        avoid_foods: list[str] | None = None,
        preferences: list[str] | None = None,
        allergens_add: list[str] | None = None,
        allergens_remove: list[str] | None = None,
        avoid_foods_add: list[str] | None = None,
        avoid_foods_remove: list[str] | None = None,
        preferences_add: list[str] | None = None,
        preferences_remove: list[str] | None = None,
    ) -> str:
        """修改健康档案任意字段。先合并当前档案再保存，写入前需用户确认。"""
        # None 表示本次不改该字段；三个列表支持整列替换与增删两类操作，由 service 层合并
        with open_session(provider) as session:
            data = ProfileService(session).patch_profile(
                user_id,
                {
                    "nickname": nickname,
                    "gender": gender,
                    "age": age,
                    "height_cm": height_cm,
                    "weight_kg": weight_kg,
                    "activity_level": activity_level,
                    "goal": goal,
                    "allergens": allergens,
                    "avoid_foods": avoid_foods,
                    "preferences": preferences,
                    "allergens_add": allergens_add,
                    "allergens_remove": allergens_remove,
                    "avoid_foods_add": avoid_foods_add,
                    "avoid_foods_remove": avoid_foods_remove,
                    "preferences_add": preferences_add,
                    "preferences_remove": preferences_remove,
                },
            )
        return json_tool(data)

    return [get_profile, patch_profile]
