"""助手工具组装：按业务收集工具，写工具再包一层确认卡。

build_assistant_tools 是助手图与业务服务之间的唯一接线点：每个请求按 user_id 新建一组
绑定了 DB session 的工具实例；查询类工具直接执行，写类工具由 WRITE_TOOLS + guard_write
统一套上 HITL 确认卡，保证模型不能直接落库。
"""

from __future__ import annotations

from langchain_core.tools import BaseTool

from app.agents.writes.contract import WRITE_TOOLS
from app.infra.db import SessionProvider
from app.tools.common import guard_write
from app.tools.fridge import fridge_tools
from app.tools.guide import guide_tools
from app.tools.kitchen import kitchen_tools
from app.tools.memory import memory_tools
from app.tools.meal_plan import meal_plan_tools
from app.tools.meals import meal_tools
from app.tools.nutrition import nutrition_tools
from app.tools.profile import profile_tools
from app.tools.shiyun import shiyun_tools


def build_assistant_tools(session_or_provider: SessionProvider, user_id: int) -> list[BaseTool]:
    """当前已接线工具；查询直接执行，写入由 HITL 拦住。"""
    # 各业务域工具闭包持有 provider 与 user_id；每次工具执行按需开短会话
    tools = [
        *fridge_tools(session_or_provider, user_id),
        *guide_tools(),
        *profile_tools(session_or_provider, user_id),
        *meal_tools(session_or_provider, user_id),
        *nutrition_tools(session_or_provider, user_id),
        *meal_plan_tools(session_or_provider, user_id),
        *kitchen_tools(session_or_provider, user_id),
        *shiyun_tools(),
        *memory_tools(session_or_provider, user_id),
    ]
    # WRITE_TOOLS 里的写工具不在上面直接注册，而是用同名 guard_write 包装后追加，
    # 运行时先对账并 interrupt 弹确认卡，确认后才由写流程调内层落库工具
    return tools + [guard_write(name) for name in WRITE_TOOLS]
