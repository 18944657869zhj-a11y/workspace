"""指南工具：只检索膳食指南片段。"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from app.modules.knowledge.schemas import AskIn
from app.modules.knowledge.service import KnowledgeService
from app.tools.common import json_tool


def guide_tools() -> list[BaseTool]:
    @tool
    def ask_guide(question: str) -> str:
        """检索膳食指南片段。question 为用户原话或改写后的问题。只返回资料，不生成最终回答。"""
        return json_tool(KnowledgeService().retrieve(AskIn(question=question, top_k=4)))

    return [ask_guide]
