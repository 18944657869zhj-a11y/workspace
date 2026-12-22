"""指南工具：只检索膳食指南片段。

把知识库检索封装成模型可调用的事实工具；只返回资料不生成结论，
最终回答由助手编排层合成，便于控制引用来源与避免模型编造指南条文。
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from app.modules.knowledge.schemas import AskIn
from app.modules.knowledge.service import KnowledgeService
from app.tools.common import json_tool


def guide_tools() -> list[BaseTool]:
    # 指南检索不依赖用户会话状态，无需 session/user_id 闭包
    @tool
    def ask_guide(question: str) -> str:
        """检索膳食指南片段。question 为用户原话或改写后的问题。只返回资料，不生成最终回答。"""
        # top_k=4 控制注入上下文的片段数量，避免检索结果过长
        return json_tool(KnowledgeService().retrieve(AskIn(question=question, top_k=4)))

    return [ask_guide]
