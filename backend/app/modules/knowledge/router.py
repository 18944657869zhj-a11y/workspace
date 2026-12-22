"""营养知识问答接口：鉴权 + 限流 + 响应包装。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.common.response import success
from app.common.upload import enforce_llm_rate_limit
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.knowledge.schemas import AskIn
from app.modules.knowledge.service import KnowledgeService

router = APIRouter(tags=["营养知识"])


@router.post("/api/knowledge/ask", summary="基于膳食指南的知识问答")
def ask(
    payload: AskIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 按 knowledge 维度限流，检索与 LLM 均在服务层完成
    enforce_llm_rate_limit(user.id, "knowledge")
    return success(KnowledgeService().ask(payload))
