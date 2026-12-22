"""鉴权接口入参 / 出参校验。

Field(description=...) 为接口文档提供中文说明，保持原样；这里只补模型用途注释。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class RegisterIn(BaseModel):
    """注册入参：用户名唯一，密码长度 6~64。"""

    username: str = Field(min_length=2, max_length=50, description="用户名或手机号")
    password: str = Field(min_length=6, max_length=64, description="密码")
    nickname: str = Field(default="膳识家用户", min_length=1, max_length=50)


class LoginIn(BaseModel):
    """登录入参：仅校验非空与长度上限，具体正确性由 AuthService 核对哈希。"""

    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=64)


class UserOut(BaseModel):
    """对外暴露的用户公开信息，不含 password_hash。"""

    id: int
    username: str
    nickname: str
    avatar: str


class AuthOut(BaseModel):
    """登录/注册成功响应：bearer token + 用户公开信息。"""

    access_token: str
    token_type: str = "bearer"
    user: UserOut
