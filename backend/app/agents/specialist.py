"""模型访问入口：新图 agent_model 通过本模块取主模型（保留旧导入路径便于测试替换）。"""

from __future__ import annotations

from app.llm.chat import get_chat_model

__all__ = ["get_chat_model"]
