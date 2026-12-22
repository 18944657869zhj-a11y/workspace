"""个性化膳食方案接口。

generate / preview / preview-replace / replace 涉及 LLM 调用并按维度限流；
save / apply-replace 为确认后落库入口，服务层在写库前再次校验过敏原和忌口。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.common.response import success
from app.common.upload import enforce_llm_rate_limit
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.meal_plan.schemas import (
    MealPlanApplyReplaceIn,
    MealPlanGenerateIn,
    MealPlanSaveIn,
    MealReplaceIn,
)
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


@router.post("/preview", summary="预览一日或一周膳食方案，不落库")
async def preview_plan(
    payload: MealPlanGenerateIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 助手侧预览走此接口，草稿可由 tools.draft 暂存供确认卡使用
    enforce_llm_rate_limit(user.id, "meal_plan")
    with session_scope() as session:
        data = await MealPlanService(session).preview_generate(
            user_id=user.id, plan_type=payload.plan_type, use_fridge=payload.use_fridge
        )
    return success(data)


@router.post("/save", summary="确认后保存膳食方案草稿")
def save_plan(
    payload: MealPlanSaveIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = MealPlanService(session).save_plan(user.id, payload.model_dump())
    return success(data)


@router.get("/latest", summary="获取最近一次膳食方案")
def latest_plan(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        data = MealPlanService(session).get_latest(user_id=user.id)
    return success({"plan": data})


@router.post("/items/{item_id}/preview-replace", summary="预览替换某一餐，不落库")
def preview_replace_plan_item(
    item_id: int,
    payload: MealReplaceIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "meal_plan_replace")
    with session_scope() as session:
        data = MealPlanService(session).preview_replace(
            user_id=user.id, item_id=item_id, reason=payload.reason
        )
    return success(data)


@router.post("/items/{item_id}/apply-replace", summary="确认后覆盖某一餐")
def apply_replace_plan_item(
    item_id: int,
    payload: MealPlanApplyReplaceIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = MealPlanService(session).apply_replace(
            user_id=user.id, item_id=item_id, draft=payload.model_dump()
        )
    return success(data)


@router.post("/items/{item_id}/replace", summary="替换方案中的某一餐")
def replace_plan_item(
    item_id: int,
    payload: MealReplaceIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 一步完成预览 + 应用，不经确认卡（前端直连接口使用）
    enforce_llm_rate_limit(user.id, "meal_plan_replace")
    with session_scope() as session:
        data = MealPlanService(session).replace_item(
            user_id=user.id, item_id=item_id, reason=payload.reason
        )
    return success(data)
