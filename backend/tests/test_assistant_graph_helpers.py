"""父图消息整形：不打真实模型。"""

from __future__ import annotations

from langchain_core.messages import AIMessage, ToolMessage

from app.agents.orchestrator import _last_ai_text, _select_tools, _sources_from_tools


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


def test_select_tools_by_name() -> None:
    class _T:
        def __init__(self, name: str) -> None:
            self.name = name

    tools = [_T("ask_guide"), _T("fridge_alerts")]
    assert [t.name for t in _select_tools(tools, ("ask_guide",))] == ["ask_guide"]


def test_build_graph_adds_create_agent_as_nodes() -> None:
    from unittest.mock import Mock

    from app.agents.orchestrator import build_assistant_graph
    from app.modules.assistant.tools import build_assistant_tools

    g = build_assistant_graph(build_assistant_tools(Mock(), user_id=1))
    # 编译图含 route + 三个专科分支
    nodes = set(g.get_graph().nodes)
    assert "route" in nodes
    assert "guide" in nodes
    assert "fridge_status" in nodes
    assert "refuse_or_handoff" in nodes
