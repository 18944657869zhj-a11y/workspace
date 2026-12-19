from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.common.response import success
from app.common.upload import enforce_llm_rate_limit
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.assistant.schemas import AssistantChatIn
from app.modules.assistant.service import AssistantService
from app.modules.auth.security import get_current_user

router = APIRouter(tags=["健康助手"])


@router.post("/api/assistant/chat", summary="健康 AI 助手对话")
def assistant_chat(
    payload: AssistantChatIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "assistant")
    with session_scope() as session:
        data = AssistantService(session).chat(
            user_id=user.id,
            message=payload.message.strip(),
            forced_intent=payload.intent,
            session_id=payload.session_id,
        )
    return success(data)
