"""测试用聊天模型：查询轮回一句固定说明。确认提交后总结写结果，不再靠关键词调写工具。"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class ScriptedChatModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "scripted-assistant"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        last_tool = next((msg for msg in reversed(messages) if isinstance(msg, ToolMessage)), None)
        if last_tool is not None and (
            not messages or messages[-1] is last_tool or isinstance(messages[-1], ToolMessage)
        ):
            content = last_tool.content if isinstance(last_tool.content, str) else str(last_tool.content)
            try:
                data = json.loads(content)
            except (TypeError, json.JSONDecodeError):
                data = None
            if isinstance(data, dict) and ("committed" in data or "error" in data):
                if data.get("committed") is True:
                    content = "修改已经按确认结果记上了。"
                elif data.get("message"):
                    content = str(data["message"])
                elif data.get("error"):
                    content = f"操作失败：{data['error']}"
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=content))])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="根据当前数据说明如下。"))])
