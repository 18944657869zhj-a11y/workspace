"""账号鉴权接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.common.response import success
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.schemas import LoginIn, RegisterIn
from app.modules.auth.security import get_current_user
from app.modules.auth.service import AuthService

router = APIRouter(prefix="/api/auth", tags=["鉴权"])


@router.post("/register", summary="注册账号")
def register(payload: RegisterIn) -> dict[str, Any]:
    with session_scope() as session:
        return success(AuthService(session).register(payload))


@router.post("/login", summary="账号登录")
def login(payload: LoginIn) -> dict[str, Any]:
    with session_scope() as session:
        return success(AuthService(session).login(payload))


@router.post("/demo", summary="体验账号一键登录")
def demo_login() -> dict[str, Any]:
    with session_scope() as session:
        return success(AuthService(session).demo_login())


@router.get("/me", summary="当前登录用户信息")
def me(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    return success({
        "id": user.id,
        "username": user.username,
        "nickname": user.nickname,
        "avatar": user.avatar,
    })
