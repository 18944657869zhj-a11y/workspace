"""账号注册、登录与演示账号服务。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.infra.tables import User as UserRow
from app.infra.tables import UserProfile as UserProfileRow
from app.modules.auth.schemas import LoginIn, RegisterIn
from app.modules.auth.security import create_access_token, hash_password, verify_password


def _user_dict(user: UserRow) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "nickname": user.nickname,
        "avatar": user.avatar,
    }


class AuthService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def register(self, payload: RegisterIn) -> dict[str, Any]:
        exists = self.session.scalar(
            select(UserRow).where(UserRow.username == payload.username, UserRow.is_deleted.is_(False))
        )
        if exists is not None:
            raise AppException("该用户名已注册", code=40900, status_code=409)

        user = UserRow(
            username=payload.username.strip(),
            password_hash=hash_password(payload.password),
            nickname=payload.nickname.strip() or payload.username.strip(),
            avatar="🥬",
        )
        self.session.add(user)
        self.session.flush()
        # 自动初始化默认健康档案
        self.session.add(UserProfileRow(user_id=user.id))
        self.session.flush()

        token = create_access_token(user.id, user.username)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}

    def login(self, payload: LoginIn) -> dict[str, Any]:
        user = self.session.scalar(
            select(UserRow).where(UserRow.username == payload.username, UserRow.is_deleted.is_(False))
        )
        if user is None or not verify_password(payload.password, user.password_hash):
            raise AppException("用户名或密码错误", code=40100, status_code=401)
        token = create_access_token(user.id, user.username)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}

    def demo_login(self) -> dict[str, Any]:
        """体验账号一键登录（幂等创建）。"""
        user = self.session.scalar(
            select(UserRow).where(UserRow.username == "demo", UserRow.is_deleted.is_(False))
        )
        if user is None:
            return self.register(RegisterIn(username="demo", password="demo123456", nickname="体验小食客"))
        token = create_access_token(user.id, user.username)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}
