from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator


class AssistantChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    intent: str | None = Field(default=None, max_length=40)
    # 会话隔离：与 JWT user_id 一起构成账本与 checkpoint 键；不传则服务端新建
    session_id: str | None = Field(default=None, max_length=80)
    # 兼容旧字段名
    thread_id: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _prefer_session_id(self) -> AssistantChatIn:
        if not self.session_id and self.thread_id:
            self.session_id = self.thread_id
        return self


class AssistantSessionCreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=80)


class AssistantResumeIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=80)
    decisions: list[dict[str, Any]] = Field(min_length=1)
