from __future__ import annotations

from pydantic import BaseModel, Field


class AssistantChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    intent: str | None = Field(default=None, max_length=40)
