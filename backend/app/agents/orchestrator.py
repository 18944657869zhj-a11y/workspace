"""对话编排（对齐保险 orchestrator）：Command 路由 + 专科 create_agent；短期记忆 Redis。"""

from __future__ import annotations

import json
from typing import Any, Sequence
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agents.fridge_status import init_fridge_agent
from app.agents.guide import init_guide_agent
from app.agents.intent import Intent, resolve_intent
from app.agents.memory import append_turn, load_session, save_session
from app.agents.state import AssistantState
from app.llm.trace import trace_config

_REFUSE_TEXT = (
    "这个问题更偏医疗诊断或处方建议，我没法替代医生或临床营养师。"
    "日常吃喝可以继续问我；涉及疾病治疗、用药、检验解读，请咨询正规医疗机构。"
)


def _select_tools(tools: Sequence[BaseTool], names: tuple[str, ...]) -> list[BaseTool]:
    wanted = set(names)
    return [t for t in tools if t.name in wanted]


def _last_user_text(state: AssistantState) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


def _route_node(state: AssistantState) -> Command[Intent]:
    previous = state.get("active_workflow") or state.get("previous_workflow") or ""
    intent = resolve_intent(
        _last_user_text(state),
        forced=state.get("forced_intent"),
        previous_workflow=str(previous) if previous else "",
    )
    return Command(
        update={
            "previous_workflow": previous or "",
            "active_workflow": intent,
            "intent": intent,
        },
        goto=intent,
    )


def _refuse_node(state: AssistantState) -> dict[str, Any]:
    return {
        "messages": [AIMessage(content=_REFUSE_TEXT)],
        "intent": "refuse_or_handoff",
        "active_workflow": "refuse_or_handoff",
    }


def build_assistant_graph(tools: Sequence[BaseTool] | None = None):
    tool_list = list(tools or [])
    graph = StateGraph(AssistantState)
    graph.add_node("route", _route_node)
    graph.add_node("guide", init_guide_agent(_select_tools(tool_list, ("ask_guide",))))
    graph.add_node("fridge_status", init_fridge_agent(_select_tools(tool_list, ("fridge_alerts",))))
    graph.add_node("refuse_or_handoff", _refuse_node)
    graph.add_edge(START, "route")
    graph.add_edge("guide", END)
    graph.add_edge("fridge_status", END)
    graph.add_edge("refuse_or_handoff", END)
    return graph.compile()


def _history_to_messages(history: list[dict[str, Any]]) -> list[BaseMessage]:
    out: list[BaseMessage] = []
    for item in history:
        role = item.get("role")
        content = str(item.get("content") or "")
        if role == "user":
            out.append(HumanMessage(content=content))
        elif role == "assistant":
            out.append(AIMessage(content=content))
    return out


def _last_ai_text(messages: list[Any]) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage) and not getattr(msg, "tool_calls", None):
            content = msg.content
            if isinstance(content, str):
                return content.strip()
            if isinstance(content, list):
                parts = [
                    p.get("text", "") if isinstance(p, dict) else str(p) for p in content
                ]
                return "".join(parts).strip()
    return ""


def _sources_from_tools(messages: list[Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    for msg in messages:
        if not isinstance(msg, ToolMessage):
            continue
        raw = msg.content if isinstance(msg.content, str) else str(msg.content)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("sources"):
            sources = list(data["sources"])
        meta = {
            **meta,
            **{k: data[k] for k in ("refused", "cached", "count") if k in data},
        }
    return sources, meta


def run_assistant(
    *,
    user_id: int,
    message: str,
    forced_intent: str | None = None,
    tools: list[Any] | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    sid = (session_id or "").strip() or uuid4().hex
    stored = load_session(user_id, sid)
    history = list(stored["messages"])
    prior = _history_to_messages(history)

    graph = build_assistant_graph(tools)
    result = graph.invoke(
        {
            "messages": [*prior, HumanMessage(content=message)],
            "user_id": user_id,
            "forced_intent": forced_intent,
            "active_workflow": stored.get("active_workflow") or "",
            "previous_workflow": stored.get("previous_workflow") or "",
        },
        config=trace_config("assistant", user_id=user_id, session_id=sid),
    )
    messages = result.get("messages") or []
    answer = _last_ai_text(messages) or ""
    active = str(result.get("active_workflow") or result.get("intent") or "")
    previous = str(stored.get("active_workflow") or stored.get("previous_workflow") or "")

    new_history = append_turn(history, user_text=message, assistant_text=answer)
    save_session(
        user_id,
        sid,
        messages=new_history,
        active_workflow=active,
        previous_workflow=previous,
    )

    sources, meta = _sources_from_tools(messages)
    return {
        "answer": answer,
        "intent": result.get("intent") or active or "guide",
        "active_workflow": active,
        "sources": sources,
        "meta": meta,
        "session_id": sid,
    }
