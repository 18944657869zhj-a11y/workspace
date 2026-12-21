"""食韵接口：按日期返回一条古籍菜谱的全部字段。"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.common.response import success
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.shiyun.service import ShiyunService

router = APIRouter(tags=["食韵"])


@router.get("/api/shiyun", summary="按日期取一条食韵菜谱")
def daily_recipe(
    day: date | None = Query(None, alias="date", description="YYYY-MM-DD，缺省为今天"),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    return success(ShiyunService().for_day(day or date.today()))
