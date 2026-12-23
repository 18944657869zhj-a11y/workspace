"""旧图（回滚开关）：route → write_gate → create_agent 专科子图；配置 use_legacy_graph 时启用。

阶段 3b 起默认走 kernel/graph.py 的单 agent 图；本文件仅在灰度回滚时装配，待观测定型后在阶段 4 下线。
"""

from __future__ import annotations

import asyncio
from typing import Any, Sequence

from langchain.agents import create_agent
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agents.catalog import SPECIALISTS, tools_for
from app.agents.kernel.context import bind_call, current_tools
from app.agents.kernel.graph import GRAPH_CACHE, _cache_key, turn_decision
from app.agents.kernel.state import AssistantState
from app.agents.observability.events import step
from app.agents.query_flow import make_load_node
from app.agents.runtime import last_user_text
from app.agents.safety.responses import LABEL_TEXT, NO_PENDING_TEXT, REFUSE_TEXT
from app.agents.specialist import get_chat_model
from app.agents.understanding.classify import INTENTS
from app.agents.writes.policy import write_action
from app.agents.writes.flow import run_write
from app.agents.writes.contract import WRITE_TOOLS
from app.agents.writes.policy import is_ack_confirmation


def _query_goto(intent: str) -> str:
    """需要预取的意图先跳 load_*，其余直接进专科节点。"""
    spec = next((item for item in SPECIALISTS if item.intent == intent), None)
    if spec and spec.needs_load:
        return f"load_{intent}"
    return intent


def _live_tool(template: BaseTool) -> BaseTool:
    """旧图专用：缓存图中的工具模板在执行时转调本轮 ContextVar 里的真实工具。"""
    guarded = bool((getattr(template, "metadata", None) or {}).get("guarded"))

    async def _invoke(**kwargs: Any) -> Any:
        for item in current_tools():
            same_guard = bool((getattr(item, "metadata", None) or {}).get("guarded")) == guarded
            if item.name == template.name and same_guard:
                return await item.ainvoke(kwargs)
        raise RuntimeError(f"tool not bound: {template.name}")

    built = StructuredTool.from_function(
        coroutine=_invoke,
        name=template.name,
        description=template.description or template.name,
        args_schema=template.args_schema,
    )
    built.metadata = dict(template.metadata or {})
    return built


def _init_legacy_specialist_agent(
    name: str,
    system_prompt: str,
    tools: Sequence[BaseTool],
    *,
    inherit_checkpointer: bool = False,
):
    """旧图专科 create_agent 工厂；新图不再使用（回滚开关保留）。"""
    kwargs: dict = {}
    if inherit_checkpointer:
        kwargs["checkpointer"] = True
    return create_agent(
        get_chat_model(),
        list(tools),
        system_prompt=system_prompt,
        state_schema=AssistantState,
        name=name,
        **kwargs,
    )


async def _route_node(state: AssistantState) -> Command[str]:
    """旧图入口：读取决策或现判，写入状态后跳写闸门。"""
    previous = state.get("active_workflow") or state.get("previous_workflow") or ""
    stored = state.get("intent_decision")
    decision = stored if isinstance(stored, dict) and stored.get("intent") in INTENTS else {}
    if not decision:
        text = last_user_text(state.get("messages") or [])
        computed = await asyncio.to_thread(
            turn_decision,
            text,
            forced=state.get("forced_intent"),
            previous_workflow=str(previous) if previous else "",
            user_id=int(state.get("user_id") or 0),
            session_id=str(state.get("session_id") or ""),
        )
        decision = computed.to_dict()
    intent = str(decision["intent"])
    step("understand", intent=intent, source=str(decision.get("source") or ""))
    bind_call(state={**dict(state), "intent": intent, "active_workflow": intent})
    return Command(
        update={
            "previous_workflow": previous or "",
            "active_workflow": intent,
            "intent": intent,
            "intent_decision": decision,
        },
        goto="write_gate",
    )


def _no_pending_node(state: AssistantState) -> dict[str, Any]:
    return {
        "messages": [AIMessage(content=NO_PENDING_TEXT)],
        "intent": "write_no_pending",
        "active_workflow": "write_no_pending",
    }


async def _write_node(state: AssistantState) -> dict[str, Any]:
    return await run_write(dict(state), current_tools())


async def _write_gate_node(state: AssistantState) -> Command[str]:
    text = last_user_text(state.get("messages") or [])
    intent = str(state.get("intent") or "")
    if is_ack_confirmation(text) and intent in {"fridge_status", "meals", "profile", "meal_plan", "nutrition"}:
        return Command(goto="write_no_pending")
    action = write_action(intent, text)
    if action in WRITE_TOOLS:
        return Command(goto="write", update={"write_handled": False})
    return Command(goto=_query_goto(intent))


def _refuse_node(state: AssistantState) -> dict[str, Any]:
    return {
        "messages": [AIMessage(content=REFUSE_TEXT)],
        "intent": "refuse_or_handoff",
        "active_workflow": "refuse_or_handoff",
    }


def _label_node(state: AssistantState) -> dict[str, Any]:
    return {
        "messages": [AIMessage(content=LABEL_TEXT)],
        "intent": "label",
        "active_workflow": "label",
    }


def build_legacy_graph(tools: Sequence[BaseTool] | None = None, checkpointer: Any = None):
    """旧专科子图装配（回滚开关）；缓存与新版分开。"""
    bind_call(tools=list(tools or []))
    key = _cache_key("legacy", checkpointer)
    cached = GRAPH_CACHE.get(key)
    if cached is not None:
        return cached
    inherit = checkpointer is not None
    tool_list = list(tools or [])
    graph = StateGraph(AssistantState)
    graph.add_node("route", _route_node)
    graph.add_node("write_gate", _write_gate_node)
    graph.add_node("write", _write_node)
    graph.add_node("write_no_pending", _no_pending_node)
    for spec in SPECIALISTS:
        if spec.fixed:
            graph.add_node(spec.intent, _label_node if spec.intent == "label" else _refuse_node)
            continue
        graph.add_node(
            spec.intent,
            _init_legacy_specialist_agent(
                f"{spec.intent}_agent",
                spec.prompt,
                [_live_tool(tool) for tool in tools_for(spec.intent, tool_list)],
                inherit_checkpointer=inherit,
            ),
        )
        if spec.needs_load:
            graph.add_node(f"load_{spec.intent}", make_load_node(spec.intent))
            graph.add_edge(f"load_{spec.intent}", spec.intent)
    graph.add_edge(START, "route")
    for spec in SPECIALISTS:
        graph.add_edge(spec.intent, END)
    graph.add_edge("write", END)
    graph.add_edge("write_no_pending", END)
    compiled = graph.compile(checkpointer=checkpointer) if checkpointer is not None else graph.compile()
    if tool_list:
        GRAPH_CACHE[key] = compiled
    return compiled
