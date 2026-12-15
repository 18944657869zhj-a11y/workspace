"""个性化膳食方案接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.common.response import success
from app.common.upload import enforce_llm_rate_limit
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.meal_plan.schemas import MealPlanGenerateIn, MealReplaceIn
from app.modules.meal_plan.service import MealPlanService

router = APIRouter(prefix="/api/meal-plan", tags=["膳食方案"])


@router.post("/generate", summary="生成一日或一周个性化膳食方案")
async def generate_plan(
    payload: MealPlanGenerateIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "meal_plan")
    with session_scope() as session:
        data = await MealPlanService(session).generate(
            user_id=user.id, plan_type=payload.plan_type, use_fridge=payload.use_fridge
        )
    return success(data)


@router.get("/latest", summary="获取最近一次膳食方案")
def latest_plan(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        data = MealPlanService(session).get_latest(user_id=user.id)
    return success({"plan": data})


@router.post("/items/{item_id}/replace", summary="替换方案中的某一餐")
def replace_plan_item(
    item_id: int,
    payload: MealReplaceIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "meal_plan_replace")
    with session_scope() as session:
        data = MealPlanService(session).replace_item(
            user_id=user.id, item_id=item_id, reason=payload.reason
        )
    return success(data)
