"""账号鉴权接口。

注册/登录/体验登录在事务内由 AuthService 完成并签发 JWT；/me 经 get_current_user 依赖取当前用户。
"""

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
    # 无需传参，首次访问时幂等创建 demo 账号
    with session_scope() as session:
        return success(AuthService(session).demo_login())


@router.get("/me", summary="当前登录用户信息")
def me(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    # 只返回公开字段，不泄露密码哈希
    return success({
        "id": user.id,
        "username": user.username,
        "nickname": user.nickname,
        "avatar": user.avatar,
    })
