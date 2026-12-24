"""账号注册、登录与演示账号服务。

注册时同步创建默认健康档案并签发 JWT；登录核对 PBKDF2 哈希；体验账号按用户名 demo 幂等创建。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.infra.cache import cache_delete
from app.infra.tables import User as UserRow
from app.infra.tables import UserProfile as UserProfileRow
from app.modules.auth.schemas import LoginIn, RegisterIn
from app.modules.auth.security import create_access_token, hash_password, verify_password


def _user_dict(user: UserRow) -> dict[str, Any]:
    # 对外只返回公开字段，绝不带上 password_hash
    return {
        "id": user.id,
        "username": user.username,
        "nickname": user.nickname,
        "avatar": user.avatar,
    }


class AuthService:
    """封装注册、登录、体验账号三条业务路径。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def register(self, payload: RegisterIn) -> dict[str, Any]:
        # 仅查未删除用户，已注销用户名允许重新注册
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
        # 自动初始化默认健康档案，避免后续读取档案时为空
        self.session.add(UserProfileRow(user_id=user.id))
        self.session.flush()

        token = create_access_token(user.id, user.username)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}

    def login(self, payload: LoginIn) -> dict[str, Any]:
        user = self.session.scalar(
            select(UserRow).where(UserRow.username == payload.username, UserRow.is_deleted.is_(False))
        )
        # 用户不存在与密码错误返回同一提示，避免用户名枚举
        if user is None or not verify_password(payload.password, user.password_hash):
            raise AppException("用户名或密码错误", code=40100, status_code=401)
        token = create_access_token(user.id, user.username)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}

    def _mark_profile_completed(self, user_id: int) -> None:
        """体验账号跳过首次个人信息引导，视为已完成填写。"""
        profile = self.session.scalar(
            select(UserProfileRow).where(
                UserProfileRow.user_id == user_id,
                UserProfileRow.is_deleted.is_(False),
            )
        )
        if profile is None:
            self.session.add(UserProfileRow(user_id=user_id, profile_completed=True))
        else:
            profile.profile_completed = True
        self.session.flush()
        # 档案缓存可能还是旧数据，清掉避免读到 completed=false
        cache_delete(f"profile:user:{user_id}")

    def demo_login(self) -> dict[str, Any]:
        """体验账号一键登录（幂等创建）。"""
        user = self.session.scalar(
            select(UserRow).where(UserRow.username == "demo", UserRow.is_deleted.is_(False))
        )
        if user is None:
            data = self.register(RegisterIn(username="demo", password="demo123456", nickname="体验小食客"))
            self._mark_profile_completed(int(data["user"]["id"]))
            return data
        self._mark_profile_completed(user.id)
        token = create_access_token(user.id, user.username)
        return {"access_token": token, "token_type": "bearer", "user": _user_dict(user)}
