from __future__ import annotations

from collections.abc import AsyncIterable
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.common.response import success
from app.common.sse import error_event
from app.common.upload import enforce_llm_rate_limit
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.assistant.schemas import AssistantChatIn, AssistantResumeIn, AssistantSessionCreateIn
from app.modules.assistant.service import AssistantService
from app.modules.auth.security import get_current_user

router = APIRouter(tags=["健康助手"])


def _checkpointer(request: Request) -> Any:
    return getattr(request.app.state, "checkpointer", None)


@router.post("/api/assistant/chat", summary="健康 AI 助手对话")
async def assistant_chat(
    payload: AssistantChatIn,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "assistant")
    with session_scope() as session:
        data = await AssistantService(session, _checkpointer(request)).chat(
            user_id=user.id,
            message=payload.message.strip(),
            forced_intent=payload.intent,
            session_id=payload.session_id,
        )
    return success(data)


@router.post(
    "/api/assistant/chat/stream",
    summary="健康 AI 助手流式对话",
    response_class=EventSourceResponse,
)
async def assistant_chat_stream(
    payload: AssistantChatIn,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> AsyncIterable[ServerSentEvent]:
    enforce_llm_rate_limit(user.id, "assistant")
    checkpointer = _checkpointer(request)
    message = payload.message.strip()
    with session_scope() as session:
        sid = AssistantService(session, checkpointer)._ensure_session(user.id, payload.session_id).id

    try:
        with session_scope() as session:
            async for event in AssistantService(session, checkpointer).chat_stream(
                user_id=user.id,
                message=message,
                forced_intent=payload.intent,
                session_id=sid,
            ):
                yield ServerSentEvent(data=event, event=str(event.get("type") or "message"))
    except Exception as exc:  # noqa: BLE001
        err = error_event(str(exc))
        yield ServerSentEvent(data=err, event="error")


@router.post("/api/assistant/chat/resume", summary="确认或取消助手写操作")
async def assistant_chat_resume(
    payload: AssistantResumeIn,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "assistant")
    with session_scope() as session:
        data = await AssistantService(session, _checkpointer(request)).resume(
            user_id=user.id,
            session_id=payload.session_id,
            decisions=payload.decisions,
        )
    return success(data)


@router.post(
    "/api/assistant/chat/resume/stream",
    summary="确认或取消助手写操作（流式）",
    response_class=EventSourceResponse,
)
async def assistant_chat_resume_stream(
    payload: AssistantResumeIn,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> AsyncIterable[ServerSentEvent]:
    enforce_llm_rate_limit(user.id, "assistant")
    checkpointer = _checkpointer(request)
    try:
        with session_scope() as session:
            async for event in AssistantService(session, checkpointer).resume_stream(
                user_id=user.id,
                session_id=payload.session_id,
                decisions=payload.decisions,
            ):
                yield ServerSentEvent(data=event, event=str(event.get("type") or "message"))
    except Exception as exc:  # noqa: BLE001
        err = error_event(str(exc))
        yield ServerSentEvent(data=err, event="error")


@router.get("/api/assistant/sessions", summary="助手会话列表")
def list_sessions(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        items = AssistantService(session).list_sessions(user.id)
    return success({"items": items})


@router.post("/api/assistant/sessions", summary="新建助手会话")
def create_session(
    payload: AssistantSessionCreateIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = AssistantService(session).create_session(user.id, payload.title)
    return success(data)


@router.get("/api/assistant/sessions/{session_id}/messages", summary="助手会话历史")
def session_messages(
    session_id: str,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = AssistantService(session).get_history(user.id, session_id)
    return success(data)


@router.get("/api/assistant/sessions/{session_id}/pending", summary="未决的写操作确认")
async def session_pending(
    session_id: str,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        pending = await AssistantService(session, _checkpointer(request)).get_pending(user.id, session_id)
    return success({"pending": pending})


@router.delete("/api/assistant/sessions/{session_id}", summary="删除助手会话")
async def delete_session(
    session_id: str,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        await AssistantService(session, _checkpointer(request)).delete_session(user.id, session_id)
    return success({"session_id": session_id})
