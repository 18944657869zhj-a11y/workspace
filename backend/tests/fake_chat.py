"""测试用聊天模型：写操作直接调对应写工具，查操作回一句固定说明。"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.agents.write_detect import fridge_delete_followup, write_action

# 测试桩用的确定性意图表：不再依赖规则路由，避免改写/测试耦合路由实现。
_TEST_INTENTS = {
    "帮我把西红柿删了": "fridge_status",
    "帮我把冰箱里的榴莲删了": "fridge_status",
    "冰箱里有什么临期的": "fridge_status",
    "今晚吃什么": "kitchen",
    "删除": "fridge_status",
}


def _fake_intent(text: str) -> str:
    blob = (text or "").strip()
    for key, intent in _TEST_INTENTS.items():
        if key in blob:
            return intent
    return "guide"


class ScriptedChatModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "scripted-assistant"

    def bind_tools(self, tools: Any, **kwargs: Any):
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        last_tool = next((msg for msg in reversed(messages) if isinstance(msg, ToolMessage)), None)
        last_human = next((msg for msg in reversed(messages) if isinstance(msg, HumanMessage)), None)
        text = ""
        if last_human is not None:
            text = last_human.content if isinstance(last_human.content, str) else str(last_human.content)
        if last_tool is not None and (
            not messages or messages[-1] is last_tool or isinstance(messages[-1], ToolMessage)
        ):
            content = last_tool.content if isinstance(last_tool.content, str) else str(last_tool.content)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=content))])
        intent = _fake_intent(text)
        action = write_action(intent, text)
        if not action and fridge_delete_followup(text):
            action = "delete_fridge_item"
        if action:
            message = AIMessage(
                content="",
                tool_calls=[{"name": action, "args": {"payload": ""}, "id": "write-1", "type": "tool_call"}],
            )
            return ChatResult(generations=[ChatGeneration(message=message)])
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="根据当前数据说明如下。"))])
