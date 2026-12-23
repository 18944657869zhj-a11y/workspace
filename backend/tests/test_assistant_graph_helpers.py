"""父图消息整形与单 agent 图结构：不打真实模型。"""

from __future__ import annotations

import asyncio

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from app.agents.kernel.runtime import last_ai_text as _last_ai_text
from app.agents.kernel.runtime import sources_from_tools as _sources_from_tools
from app.agents.kernel.runtime import visible_stream_text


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


def test_build_graph_is_single_agent_and_reuses_saver() -> None:
    from unittest.mock import Mock

    from app.agents.orchestrator import build_assistant_graph
    from app.tools.assistant import build_assistant_tools

    tools = build_assistant_tools(Mock(), user_id=1)
    g = build_assistant_graph(tools)
    again = build_assistant_graph(build_assistant_tools(Mock(), user_id=2))
    # 图不再持有用户工具，缓存只按 saver 复用：换用户工具仍返回同一张已编译图。
    assert again is g
    nodes = set(g.get_graph().nodes)
    assert {"understand", "safety_gate", "prefetch", "agent_model", "agent_tools"} <= nodes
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
        assert name not in nodes


def _run_plain(text: str, *, active_workflow: str = "") -> dict:
    from app.agents.kernel.runtime import run_assistant
    from langgraph.checkpoint.memory import InMemorySaver

    return asyncio.run(
        run_assistant(
            user_id=1,
            session_id="parity",
            packed_messages=[{"role": "user", "content": text}],
            tools=[],
            checkpointer=InMemorySaver(),
            thread_id=f"1:parity:{text}",
            active_workflow=active_workflow,
        )
    )


def test_safety_fixed_responses_on_single_agent_graph() -> None:
    """安全类回归：医疗拒答/配料表/无卡确认句走 safety_gate 固定文案，不进入模型。"""
    from app.agents.safety.responses import LABEL_TEXT, NO_PENDING_TEXT, REFUSE_TEXT

    out = _run_plain("帮我确诊一下是不是糖尿病")
    assert out["answer"] == REFUSE_TEXT
    assert out["intent"] == "refuse_or_handoff"

    out = _run_plain("帮我看看配料表")
    assert out["answer"] == LABEL_TEXT
    assert out["intent"] == "label"

    out = _run_plain("确定", active_workflow="fridge_status")
    assert out["answer"] == NO_PENDING_TEXT
    # 无卡确认句保留原写流程意图，不生成 write_no_pending 污染下一轮 previous_workflow。
    assert out["intent"] == "fridge_status"
