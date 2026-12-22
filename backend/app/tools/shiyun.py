"""食韵工具：按日期取一条古籍菜谱。"""

from __future__ import annotations

from datetime import date

from langchain_core.tools import BaseTool, tool

from app.modules.shiyun.service import ShiyunService
from app.tools.common import json_tool


def shiyun_tools() -> list[BaseTool]:
    @tool
    def shiyun_today(day: str | None = None) -> str:
        """按日期取一条食韵菜谱，缺省为今天。"""
        target = date.fromisoformat(day) if day else date.today()
        return json_tool(ShiyunService().for_day(target))

    return [shiyun_today]
