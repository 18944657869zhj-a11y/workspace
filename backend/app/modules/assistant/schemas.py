"""健康助手 HTTP 请求体模型：校验并承载对话、建会话、确认写操作三类入参。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator


class AssistantChatIn(BaseModel):
    """普通对话与流式对话共用的请求体；意图由助手自动判定，不接受外部强制指定。"""

    message: str = Field(min_length=1, max_length=500)
    # 调试开关：true 时本轮推送 step 事件（等价临时开启 debug_assistant）
    debug: bool = False
    # 会话隔离：与 JWT user_id 一起构成账本与 checkpoint 键；不传则服务端新建
    session_id: str | None = Field(default=None, max_length=80)
    # 兼容旧字段名
    thread_id: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _prefer_session_id(self) -> AssistantChatIn:
        # 统一收敛到 session_id，旧客户端传 thread_id 时仍可续接同一会话
        if not self.session_id and self.thread_id:
            self.session_id = self.thread_id
        return self


class AssistantSessionCreateIn(BaseModel):
    """新建会话的可选标题，未填时由 service 落到默认标题「新对话」。"""

    title: str | None = Field(default=None, max_length=80)


class MemoryCreateIn(BaseModel):
    """记忆管理页新增条目请求体。"""

    target: str | None = Field(default=None, max_length=20)
    kind: str = Field(min_length=1, max_length=40)
    content: str = Field(min_length=1, max_length=1000)


class MemoryUpdateIn(BaseModel):
    """记忆管理页编辑条目请求体；未传 target/kind 时保留原值。"""

    target: str | None = Field(default=None, max_length=20)
    kind: str | None = Field(default=None, max_length=40)
    content: str = Field(min_length=1, max_length=1000)


class AssistantResumeIn(BaseModel):
    """确认/修改/取消写操作的请求体：decisions 与确认卡中的 action_requests 一一对应。"""

    session_id: str = Field(min_length=1, max_length=80)
    decisions: list[dict[str, Any]] = Field(min_length=1)
