"""父图消息整形：不打真实模型。"""

from __future__ import annotations

from langchain_core.messages import AIMessage, ToolMessage

from langchain_core.messages import AIMessageChunk

from app.agents.runtime import last_ai_text as _last_ai_text
from app.agents.runtime import sources_from_tools as _sources_from_tools
from app.agents.runtime import visible_stream_text


def test_last_ai_text_skips_tool_call_message() -> None:
    messages = [
        AIMessage(content="", tool_calls=[{"name": "ask_guide", "args": {}, "id": "1"}]),
        ToolMessage(content='{"answer":"少盐","sources":[{"title":"a"}]}', tool_call_id="1"),
        AIMessage(content="建议少盐。"),
    ]
    assert _last_ai_text(messages) == "建议少盐。"
    sources, meta = _sources_from_tools(messages)
    assert sources == [{"title": "a"}]
    assert meta == {}


def test_visible_stream_text_skips_tools() -> None:
    assert visible_stream_text(AIMessage(content="少盐")) == "少盐"
    assert visible_stream_text(AIMessageChunk(content="建议")) == "建议"
    assert visible_stream_text(ToolMessage(content="{}", tool_call_id="1")) == ""
    assert (
        visible_stream_text(
            AIMessage(content="", tool_calls=[{"name": "ask_guide", "args": {}, "id": "1"}])
        )
        == ""
    )


def test_build_graph_adds_create_agent_as_nodes() -> None:
    from unittest.mock import Mock

    from app.agents.orchestrator import build_assistant_graph
    from app.tools.assistant import build_assistant_tools

    tools = build_assistant_tools(Mock(), user_id=1)
    g = build_assistant_graph(tools)
    again = build_assistant_graph(build_assistant_tools(Mock(), user_id=2))
    assert again is g
    nodes = set(g.get_graph().nodes)
    for name in (
        "route",
        "guide",
        "fridge_status",
        "meals",
        "nutrition",
        "profile",
        "meal_plan",
        "kitchen",
        "shiyun",
        "label",
        "chitchat",
        "refuse_or_handoff",
        "load_fridge_status",
        "load_nutrition",
        "load_guide",
    ):
        assert name in nodes
