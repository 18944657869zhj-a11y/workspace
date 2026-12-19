"""助手 LangChain Tools：modules 侧工厂，用 @tool 包业务能力。

ai 层只收 BaseTool 列表做 bind_tools / create_react_agent，禁止反向 import modules。
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.modules.fridge.service import FridgeService
from app.modules.knowledge.schemas import AskIn
from app.modules.knowledge.service import KnowledgeService


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def build_assistant_tools(session: Session, user_id: int) -> list[BaseTool]:
    """当前已接线工具；catalog 里 planned 的接好后在此追加 @tool。"""

    @tool
    def fridge_alerts() -> str:
        """查询用户冰箱临期与过期预警，返回 JSON（alerts/count/counts）。"""
        return _json(FridgeService(session).alerts(user_id=user_id))

    @tool
    def ask_guide(question: str) -> str:
        """基于膳食指南 RAG 回答营养/食品安全问题。question 为用户原话或改写后的问题。"""
        return _json(KnowledgeService().ask(AskIn(question=question, top_k=4)))

    return [fridge_alerts, ask_guide]
