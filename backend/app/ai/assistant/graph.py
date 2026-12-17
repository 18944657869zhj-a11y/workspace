"""助手父图：route → dispatch → respond。节点少、可读。"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.ai.assistant.intent import resolve_intent
from app.ai.assistant.skills.base import SkillContext, SkillReply
from app.ai.assistant.skills.registry import get_skill


class AssistantState(TypedDict, total=False):
    user_id: int
    message: str
    forced_intent: str | None
    intent: str
    text: str
    sources: list[dict[str, Any]]
    meta: dict[str, Any]
    hooks: dict[str, Any]


def _route(state: AssistantState) -> dict[str, Any]:
    intent = resolve_intent(state["message"], state.get("forced_intent"))
    return {"intent": intent}


def _dispatch(state: AssistantState) -> dict[str, Any]:
    skill = get_skill(state["intent"])
    reply: SkillReply = skill.run(
        SkillContext(
            user_id=state["user_id"],
            message=state["message"],
            intent=state["intent"],
            forced_intent=state.get("forced_intent"),
            hooks=state.get("hooks") or {},
        )
    )
    return {
        "text": reply.text,
        "sources": reply.sources,
        "meta": reply.meta,
        "intent": reply.intent or state["intent"],
    }


def _respond(state: AssistantState) -> dict[str, Any]:
    return {}


def _build():
    graph = StateGraph(AssistantState)
    graph.add_node("route", _route)
    graph.add_node("dispatch", _dispatch)
    graph.add_node("respond", _respond)
    graph.add_edge(START, "route")
    graph.add_edge("route", "dispatch")
    graph.add_edge("dispatch", "respond")
    graph.add_edge("respond", END)
    return graph.compile()


assistant_graph = _build()


def run_assistant(
    *,
    user_id: int,
    message: str,
    forced_intent: str | None = None,
    hooks: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = assistant_graph.invoke(
        {
            "user_id": user_id,
            "message": message,
            "forced_intent": forced_intent,
            "hooks": hooks or {},
        }
    )
    return {
        "answer": result.get("text") or "",
        "intent": result.get("intent") or "guide",
        "sources": result.get("sources") or [],
        "meta": result.get("meta") or {},
    }
