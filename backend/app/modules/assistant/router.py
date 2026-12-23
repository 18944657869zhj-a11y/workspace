"""健康助手 HTTP 路由：普通/SSE 流式对话、写操作确认、会话增删改查。

所有端点都经 get_current_user 取 JWT 身份，user_id 贯穿限流、会话隔离和 checkpoint 键；
业务全部委托给 AssistantService，这里只做参数解包、SSE 事件封装和错误兜底。
"""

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
from app.modules.assistant.schemas import (
    AssistantChatIn,
    AssistantResumeIn,
    AssistantSessionCreateIn,
    MemoryCreateIn,
    MemoryUpdateIn,
)
from app.modules.assistant.service import AssistantService
from app.modules.auth.security import get_current_user

router = APIRouter(tags=["健康助手"])


def _checkpointer(request: Request) -> Any:
    # checkpointer 在应用启动时挂到 app.state，LangGraph 用它持久化 interrupt 与图状态
    return getattr(request.app.state, "checkpointer", None)


@router.post("/api/assistant/chat", summary="健康 AI 助手对话")
async def assistant_chat(
    payload: AssistantChatIn,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 按用户维度做 LLM 频率限制，防止助手接口被刷
    enforce_llm_rate_limit(user.id, "assistant")
    with session_scope() as session:
        # 去掉首尾空白后再交给服务层，避免空白消息进入历史与摘要
        data = await AssistantService(session, _checkpointer(request)).chat(
            user_id=user.id,
            message=payload.message.strip(),
            session_id=payload.session_id,
            debug=payload.debug,
        )
    # 可能被 interrupt 打断返回 interrupted=True，由前端弹确认卡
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
    # 流式响应前先在一个短事务里确定会话 id，保证后续流式事件都带同一个 session_id
    with session_scope() as session:
        sid = AssistantService(session, checkpointer)._ensure_session(user.id, payload.session_id).id

    try:
        with session_scope() as session:
            async for event in AssistantService(session, checkpointer).chat_stream(
                user_id=user.id,
                message=message,
                session_id=sid,
                debug=payload.debug,
            ):
                # SSE 的 event 名取事件里的 type（delta / interrupt / result / done），缺省为 message
                yield ServerSentEvent(data=event, event=str(event.get("type") or "message"))
    except Exception as exc:  # noqa: BLE001
        # 流已开始后不能抛 HTTP 异常，只能以 error 事件告知前端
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
        # decisions 经服务层归一化后恢复被 interrupt 的图，确认后才会真正落库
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
    # 只列当前用户未软删除的会话，按更新时间倒序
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
    # 归属校验由服务层 get_owned 完成，防止越权读他人会话
    with session_scope() as session:
        data = AssistantService(session).get_history(user.id, session_id)
    return success(data)


@router.get("/api/assistant/sessions/{session_id}/pending", summary="未决的写操作确认")
async def session_pending(
    session_id: str,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 页面刷新后前端据此还原确认卡，pending 内含补全后的 action_requests
    with session_scope() as session:
        pending = await AssistantService(session, _checkpointer(request)).get_pending(user.id, session_id)
    return success({"pending": pending})


@router.delete("/api/assistant/sessions/{session_id}", summary="删除助手会话")
async def delete_session(
    session_id: str,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 同时软删消息、清缓存并删除 checkpoint 线程，避免旧 interrupt 残留
    with session_scope() as session:
        await AssistantService(session, _checkpointer(request)).delete_session(user.id, session_id)
    return success({"session_id": session_id})

@router.get("/api/assistant/memories", summary="列出长期记忆条目与容量")
def list_assistant_memories(
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = AssistantService(session, _checkpointer(request)).list_memory_entries(user.id)
    return success(data)


@router.post("/api/assistant/memories", summary="新增长期记忆条目")
def create_assistant_memory(
    payload: MemoryCreateIn,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = AssistantService(session, _checkpointer(request)).add_memory_entry(
            user.id,
            target=payload.target or "",
            kind=payload.kind,
            content=payload.content,
        )
    return success(data)


@router.put("/api/assistant/memories/{memory_id}", summary="编辑长期记忆条目")
def update_assistant_memory(
    memory_id: int,
    payload: MemoryUpdateIn,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = AssistantService(session, _checkpointer(request)).update_memory_entry(
            user.id,
            memory_id,
            target=payload.target or "",
            kind=payload.kind or "",
            content=payload.content,
        )
    return success(data)


@router.delete("/api/assistant/memories/{memory_id}", summary="删除长期记忆条目")
def delete_assistant_memory(
    memory_id: int,
    request: Request,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = AssistantService(session, _checkpointer(request)).delete_memory_entry(user.id, memory_id)
    return success(data)
