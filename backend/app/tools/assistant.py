"""助手工具组装：按业务收集工具，写工具再包一层确认卡。"""

from __future__ import annotations

from langchain_core.tools import BaseTool
from sqlalchemy.orm import Session

from app.agents.write_const import WRITE_TOOLS
from app.tools.common import guard_write
from app.tools.fridge import fridge_tools
from app.tools.guide import guide_tools
from app.tools.kitchen import kitchen_tools
from app.tools.meal_plan import meal_plan_tools
from app.tools.meals import meal_tools
from app.tools.nutrition import nutrition_tools
from app.tools.profile import profile_tools
from app.tools.shiyun import shiyun_tools


def build_assistant_tools(session: Session, user_id: int) -> list[BaseTool]:
    """当前已接线工具；查询直接执行，写入由 HITL 拦住。"""
    tools = [
        *fridge_tools(session, user_id),
        *guide_tools(),
        *profile_tools(session, user_id),
        *meal_tools(session, user_id),
        *nutrition_tools(session, user_id),
        *meal_plan_tools(session, user_id),
        *kitchen_tools(session, user_id),
        *shiyun_tools(),
    ]
    return tools + [guard_write(name) for name in WRITE_TOOLS]
