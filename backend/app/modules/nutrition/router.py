"""营养汇总、趋势与周报接口。

所有端点经 get_current_user 鉴权并以 user.id 隔离数据；周报生成后单独开事务落库。
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.common.response import success
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.nutrition.service import NutritionService, build_advice, build_weekly_report

router = APIRouter(tags=["营养"])


@router.get("/api/nutrition/summary", summary="今日营养汇总（按用户档案动态目标）")
def nutrition_summary(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        data = NutritionService(session).today_summary(user_id=user.id)
    return success(data)


@router.get("/api/nutrition/advice", summary="今日膳食改进建议")
def nutrition_advice(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    # 先算汇总再在事务外生成建议（纯函数不占数据库连接）
    with session_scope() as session:
        summary = NutritionService(session).today_summary(user_id=user.id)
    return success(build_advice(summary))


@router.get("/api/nutrition/trend", summary="近 N 天营养与指数趋势")
def nutrition_trend(
    days: int = Query(default=7, ge=1, le=30),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = NutritionService(session).trend(user_id=user.id, days=days)
    return success(data)


@router.post("/api/nutrition/weekly-report", summary="生成并保存近 7 天营养周报")
def nutrition_weekly_report(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        trend_data = NutritionService(session).trend(user_id=user.id, days=7)
    report = build_weekly_report(trend_data)
    # 近 7 天含今天共 7 天，起点为今天减 6 天
    end_d = date.today()
    start_d = end_d - timedelta(days=6)
    with session_scope() as session:
        NutritionService(session).save_weekly_report(user.id, start_d, end_d, report)
    return success(report)
