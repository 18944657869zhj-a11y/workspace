"""三餐记录接口：含今日记录、历史列表、一键复刻与逻辑删除。

所有端点经 get_current_user 鉴权，user.id 贯穿到服务层做数据归属隔离。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.common.response import success
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.meals.schemas import MealCreate
from app.modules.meals.service import MealService

router = APIRouter(tags=["记餐"])


@router.post("/api/meals", summary="记录一餐")
def create_meal(
    payload: MealCreate,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        meal_id = MealService(session).create(payload, user_id=user.id)
    return success({"meal_id": meal_id})


@router.get("/api/meals/today", summary="获取今日三餐记录")
def meals_today(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        meals = MealService(session).today(user_id=user.id)
    return success({"meals": meals})


@router.get("/api/meals/history", summary="获取近期饮食记录")
def meals_history(
    days: int = Query(default=7, ge=1, le=90),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 限制查询窗口 1~90 天，避免一次拉出过多历史
    with session_scope() as session:
        meals = MealService(session).history(days=days, user_id=user.id)
    return success({"meals": meals})


@router.post("/api/meals/{meal_id}/clone", summary="一键复刻该餐到今日")
def clone_meal(
    meal_id: int,
    meal_type: str | None = Query(default=None),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # meal_type 可选，用于把早餐复刻成午餐等场景
    with session_scope() as session:
        new_id = MealService(session).clone_meal(meal_id, user_id=user.id, target_meal_type=meal_type)
    return success({"meal_id": new_id})


@router.delete("/api/meals/{meal_id}", summary="删除一餐（逻辑删除）")
def delete_meal(
    meal_id: int,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        deleted = MealService(session).delete(meal_id, user_id=user.id)
    return success({"success": deleted})
