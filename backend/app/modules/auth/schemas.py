"""鉴权接口入参 / 出参校验。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class RegisterIn(BaseModel):
    username: str = Field(min_length=2, max_length=50, description="用户名或手机号")
    password: str = Field(min_length=6, max_length=64, description="密码")
    nickname: str = Field(default="膳识家用户", min_length=1, max_length=50)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=64)


class UserOut(BaseModel):
    id: int
    username: str
    nickname: str
    avatar: str


class AuthOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
