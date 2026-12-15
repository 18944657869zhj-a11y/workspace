"""用户健康档案接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.common.response import success
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.profile.schemas import ProfileUpdateIn
from app.modules.profile.service import ProfileService

router = APIRouter(prefix="/api/profile", tags=["健康档案"])


@router.get("", summary="获取当前用户健康档案与每日营养目标")
def get_profile(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        return success(ProfileService(session).get_profile(user.id))


@router.put("", summary="更新健康档案并重算营养目标")
def update_profile(
    payload: ProfileUpdateIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        return success(ProfileService(session).update_profile(user.id, payload))
