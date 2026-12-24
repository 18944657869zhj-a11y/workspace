"""功能使用记录接口：写入记录、分页列表、详情回看与删除。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.common.response import success
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.usage.schemas import UsageRecordIn
from app.modules.usage.service import UsageService

router = APIRouter(prefix="/api/usage", tags=["功能使用记录"])


@router.post("/records", summary="新增一条功能使用记录")
def create_record(
    payload: UsageRecordIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        return success(UsageService(session).create(user.id, payload))


@router.get("/records", summary="分页获取功能使用记录列表")
def list_records(
    feature_key: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = UsageService(session).list(
            user_id=user.id, feature_key=feature_key, limit=limit, offset=offset
        )
    return success(data)


@router.get("/records/{record_id}", summary="查看单条使用记录及生成结果")
def get_record(
    record_id: int,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        return success(UsageService(session).detail(user.id, record_id))


@router.delete("/records/{record_id}", summary="删除单条使用记录")
def delete_record(
    record_id: int,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        deleted = UsageService(session).delete(user.id, record_id)
    return success({"success": deleted})
