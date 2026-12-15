"""LangChain 基础设施：全项目唯一的模型入口。

上层只依赖 ChatModel 接口，不再出现 openai SDK 裸调用；
换模型（DashScope / Ollama / 其他）只需改这里。
"""

from app.llm.chat import get_chat_model

__all__ = ["get_chat_model"]
