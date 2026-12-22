"""营养工具：今日汇总、趋势、指南片段、保存周报。

前三个是只读查询，save_weekly_report 会落库周报；所有工具都闭包绑定 user_id，
避免模型通过参数越权读写他人营养数据。
"""

from __future__ import annotations

from datetime import date, timedelta

from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.modules.nutrition.service import NutritionService, advice_facts, build_weekly_report
from app.tools.common import json_tool


def nutrition_tools(session: Session, user_id: int) -> list[BaseTool]:
    @tool
    def nutrition_summary() -> str:
        """查询今日营养汇总与目标达成。"""
        return json_tool(NutritionService(session).today_summary(user_id=user_id))

    @tool
    def nutrition_trend(days: int = 7) -> str:
        """查询近几天营养趋势。"""
        return json_tool(NutritionService(session).trend(user_id=user_id, days=days))

    @tool
    def nutrition_advice() -> str:
        """检索今日营养缺口对应的指南片段，不生成建议正文。"""
        # 先算今日汇总，再据此检索对应缺口的事实片段，不直接下结论
        summary = NutritionService(session).today_summary(user_id=user_id)
        return json_tool(advice_facts(summary))

    @tool
    def save_weekly_report() -> str:
        """生成并保存近 7 天营养周报。写入前需用户确认。"""
        trend_data = NutritionService(session).trend(user_id=user_id, days=7)
        report = build_weekly_report(trend_data)
        # 近 7 天含今天共 7 天，起点为今天减 6 天
        end_d = date.today()
        start_d = end_d - timedelta(days=6)
        NutritionService(session).save_weekly_report(user_id, start_d, end_d, report)
        return json_tool(report)

    return [nutrition_summary, nutrition_trend, nutrition_advice, save_weekly_report]
