"""对话编排（对齐保险 orchestrator）：Command 路由 + 专科 create_agent。

会话原文由调用方从 MySQL 装入；本模块负责组图、续跑未完成 checkpoint、取出可见回答。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any, Sequence

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agents.fridge_status import init_fridge_agent
from app.agents.guide import init_guide_agent
from app.agents.intent import INTENTS, Intent, resolve_intent, rule_route
from app.agents.query_flow import LOAD_INTENTS, make_load_node
from app.agents.specialist import init_specialist_agent
from app.agents.state import AssistantState
from app.agents.write_flow import (
    classify_write,
    clear_write_draft,
    is_query_turn,
    is_write_turn,
    last_write_draft,
    run_write,
)
from app.llm.trace import trace_config

_REFUSE_TEXT = (
    "这个问题更偏医疗诊断或处方建议，我没法替代医生或临床营养师。"
    "日常吃喝可以继续问我；涉及疾病治疗、用药、检验解读，请咨询正规医疗机构。"
)
_LABEL_TEXT = (
    "配料表和食查查需要拍照识别，助手对话里不能收图片。"
    "请到首页「配料/进口」入口上传照片，我会按你的过敏原和忌口做拦截。"
)
_PROMPTS = {
    "meals": (
        "你是膳识家记餐助手。系统消息里的当前真实数据是唯一依据。"
        "查询时根据这些数据说明已记录的餐食，不要编造摄入数字。"
        "用户要记餐、复刻或删除时，不要说只能查询，也不要声称已经记好；"
        "写入由确认卡完成，确认前不会入库。克重不知道时也走确认卡，不要在对话里自行估算营养。"
        "若菜品可能撞上过敏原或忌口，要明确告诉用户。"
    ),
    "nutrition": (
        "你是膳识家营养助手。系统消息里的当前真实数据是唯一依据。"
        "你只做查询和说明。不要编造摄入数字。"
    ),
    "profile": (
        "你是膳识家档案助手。系统消息里的当前真实数据是唯一依据。"
        "你只做查询和说明。不要漏掉未提及的字段。"
    ),
    "meal_plan": (
        "你是膳识家膳食方案助手。系统消息里的当前真实数据是唯一依据。"
        "你只做查询和说明。必须遵守过敏原和忌口。"
    ),
    "kitchen": (
        "你是膳识家厨房助手。系统消息里的当前真实数据是唯一依据。"
        "生成结果不写入饮食或冰箱。不要编造菜谱。"
    ),
    "shiyun": "你是膳识家食韵助手。系统消息里的当前真实数据是唯一依据，按原文与做法简洁介绍。",
    "chitchat": (
        "你是膳识家助手青小橙。用户在寒暄或闲聊时简短回应，并提示可以问记餐、冰箱、档案、方案、指南。"
        "不要调用任何工具，不要检索膳食指南。"
    ),
}
def _last_user_text(state: AssistantState) -> str:
    for msg in reversed(state.get("messages") or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


def _recent_user_text(messages: list[Any], limit: int = 4) -> str:
    texts: list[str] = []
    for msg in messages or []:
        if isinstance(msg, HumanMessage):
            content = msg.content
            texts.append(content if isinstance(content, str) else str(content))
    return "\n".join(texts[-limit:])


def _query_goto(intent: str) -> str:
    return f"load_{intent}" if intent in LOAD_INTENTS else intent


async def _should_write(
    intent: str,
    last: str,
    recent: str,
    user_id: int,
    session_id: str = "",
) -> bool:
    if is_write_turn(intent, last):
        return True
    if is_query_turn(last):
        if session_id:
            clear_write_draft(user_id, session_id)
        return False
    if intent == "meals" and last_write_draft(user_id, session_id):
        return True
    decided = await classify_write(intent, last, user_id, cache_text=last)
    return bool(decided.get("write"))


async def _route_node(state: AssistantState) -> Command[str]:
    previous = state.get("active_workflow") or state.get("previous_workflow") or ""
    text = _last_user_text(state)
    intent = resolve_intent(
        text,
        forced=state.get("forced_intent"),
        previous_workflow=str(previous) if previous else "",
    )
    recent = _recent_user_text(list(state.get("messages") or [])) or text
    user_id = int(state.get("user_id") or 0)
    session_id = str(state.get("session_id") or "")
    draft = last_write_draft(user_id, session_id)
    ruled = rule_route(text, str(previous) if previous else "")
    if draft and ruled and ruled != "meals":
        clear_write_draft(user_id, session_id)
        draft = None
    if draft and not is_query_turn(text) and (intent == "meals" or ruled is None):
        intent = "meals"
    write = await _should_write(intent, text, recent, user_id, session_id)
    return Command(
        update={
            "previous_workflow": previous or "",
            "active_workflow": intent,
            "intent": intent,
        },
        goto="write" if write else _query_goto(intent),
    )


def _refuse_node(state: AssistantState) -> dict[str, Any]:
    return {
        "messages": [AIMessage(content=_REFUSE_TEXT)],
        "intent": "refuse_or_handoff",
        "active_workflow": "refuse_or_handoff",
    }


def _label_node(state: AssistantState) -> dict[str, Any]:
    return {
        "messages": [AIMessage(content=_LABEL_TEXT)],
        "intent": "label",
        "active_workflow": "label",
    }


def build_assistant_graph(tools: Sequence[BaseTool] | None = None, checkpointer: Any = None):
    inherit = checkpointer is not None
    tool_list = list(tools or [])
    graph = StateGraph(AssistantState)
    graph.add_node("route", _route_node)
    graph.add_node("guide", init_guide_agent(inherit_checkpointer=inherit))
    graph.add_node("fridge_status", init_fridge_agent(inherit_checkpointer=inherit))
    for intent, prompt in _PROMPTS.items():
        graph.add_node(
            intent,
            init_specialist_agent(
                f"{intent}_agent",
                prompt,
                [],
                inherit_checkpointer=inherit,
            ),
        )
    for intent in LOAD_INTENTS:
        graph.add_node(f"load_{intent}", make_load_node(intent, tool_list))
        graph.add_edge(f"load_{intent}", intent)
    graph.add_node("label", _label_node)
    graph.add_node("refuse_or_handoff", _refuse_node)

    async def _write_node(state: AssistantState) -> dict[str, Any]:
        return await run_write(state, tool_list)

    graph.add_node("write", _write_node)
    graph.add_edge(START, "route")
    for intent in INTENTS:
        graph.add_edge(intent, END)
    graph.add_edge("write", END)
    return graph.compile(checkpointer=checkpointer) if checkpointer is not None else graph.compile()


def history_to_messages(history: list[dict[str, Any]]) -> list[BaseMessage]:
    out: list[BaseMessage] = []
    for item in history:
        role = item.get("role")
        content = str(item.get("content") or "")
        if role == "system":
            out.append(SystemMessage(content=content))
        elif role == "user":
            out.append(HumanMessage(content=content))
        elif role == "assistant":
            out.append(AIMessage(content=content))
    return out


def visible_stream_text(msg: Any) -> str:
    """只把用户能看的回答增量拿出来，工具调用和 ToolMessage 不往前端推。"""
    if isinstance(msg, (ToolMessage, SystemMessage)):
        return ""
    if getattr(msg, "tool_call_chunks", None) or getattr(msg, "tool_calls", None):
        return ""
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text", "") if isinstance(p, dict) else str(p) for p in content]
        return "".join(parts)
    return ""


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


def checkpoint_incomplete(snapshot: Any) -> bool:
    nxt = getattr(snapshot, "next", None) or ()
    return bool(nxt)


def snapshot_interrupts(snapshot: Any) -> tuple[Any, ...]:
    items = tuple(getattr(snapshot, "interrupts", None) or ())
    if items:
        return items
    found: list[Any] = []
    for task in getattr(snapshot, "tasks", None) or ():
        found.extend(getattr(task, "interrupts", None) or ())
    return tuple(found)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


def interrupt_payload(interrupts: tuple[Any, ...] | list[Any]) -> dict[str, Any]:
    items = []
    for item in interrupts:
        value = getattr(item, "value", item)
        items.append({
            "id": str(getattr(item, "id", "") or ""),
            "value": _jsonable(value),
        })
    first = items[0]["value"] if items else {}
    requests = []
    if isinstance(first, dict):
        requests = list(first.get("action_requests") or [])
        if not requests and first.get("name"):
            requests = [first]
    return {"interrupts": items, "action_requests": requests}


def _unwrap_graph_result(result: Any) -> tuple[dict[str, Any], tuple[Any, ...]]:
    interrupts = tuple(getattr(result, "interrupts", None) or ())
    value = getattr(result, "value", result)
    if isinstance(value, dict):
        return value, interrupts
    return dict(value or {}), interrupts


def _graph_config(user_id: int, session_id: str, thread_id: str) -> dict[str, Any]:
    config = dict(trace_config("assistant", user_id=user_id, session_id=session_id) or {})
    config["configurable"] = {"thread_id": thread_id}
    return config


def _last_packed_user(packed_messages: list[dict[str, Any]]) -> str:
    for item in reversed(packed_messages or []):
        if item.get("role") == "user":
            return str(item.get("content") or "")
    return ""


def _recent_packed_user(packed_messages: list[dict[str, Any]], limit: int = 4) -> str:
    texts = [str(item.get("content") or "") for item in packed_messages or [] if item.get("role") == "user"]
    return "\n".join(texts[-limit:])


def hide_write_stream(
    packed_messages: list[dict[str, Any]],
    *,
    forced_intent: str | None = None,
    previous_workflow: str = "",
    active_workflow: str = "",
) -> bool:
    text = _last_packed_user(packed_messages)
    previous = active_workflow or previous_workflow or ""
    intent = resolve_intent(text, forced=forced_intent, previous_workflow=previous)
    return is_write_turn(intent, text)


async def should_hide_write_stream(
    packed_messages: list[dict[str, Any]],
    *,
    user_id: int = 0,
    forced_intent: str | None = None,
    previous_workflow: str = "",
    active_workflow: str = "",
    session_id: str = "",
) -> bool:
    text = _last_packed_user(packed_messages)
    previous = active_workflow or previous_workflow or ""
    intent = resolve_intent(text, forced=forced_intent, previous_workflow=previous)
    recent = _recent_packed_user(packed_messages) or text
    return await _should_write(intent, text, recent, user_id, session_id)


def _result_payload(result: dict[str, Any], previous_workflow: str) -> dict[str, Any]:
    messages = result.get("messages") or []
    answer = _last_ai_text(messages) or ""
    active = str(result.get("active_workflow") or result.get("intent") or "")
    sources, meta = _sources_from_tools(messages)
    return {
        "answer": answer,
        "intent": result.get("intent") or active or "guide",
        "active_workflow": active,
        "previous_workflow": previous_workflow,
        "sources": sources,
        "meta": meta,
        "messages": messages,
    }


async def _prepare_run(
    *,
    user_id: int,
    session_id: str,
    packed_messages: list[dict[str, Any]],
    forced_intent: str | None,
    tools: list[Any] | None,
    previous_workflow: str,
    active_workflow: str,
    checkpointer: Any,
    thread_id: str,
) -> tuple[Any, dict[str, Any], dict[str, Any] | None]:
    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    config = _graph_config(user_id, session_id, thread_id or session_id)
    if checkpointer is not None:
        snapshot = await graph.aget_state(config)
        if snapshot_interrupts(snapshot):
            # HITL 未决：调用方不得用空 payload 续跑，否则会再次抛出中断
            return graph, config, {"__hitl__": True}
        if checkpoint_incomplete(snapshot):
            return graph, config, None
        # 上一轮已跑完：清掉旧图状态，改用账本窗口重新组装，避免 checkpoint 无限追加历史
        if snapshot.values:
            await checkpointer.adelete_thread(config["configurable"]["thread_id"])
    payload = {
        "messages": history_to_messages(packed_messages),
        "user_id": user_id,
        "session_id": session_id,
        "forced_intent": forced_intent,
        "active_workflow": active_workflow or "",
        "previous_workflow": previous_workflow or "",
    }
    return graph, config, payload


async def run_assistant(
    *,
    user_id: int,
    session_id: str,
    packed_messages: list[dict[str, Any]],
    forced_intent: str | None = None,
    tools: list[Any] | None = None,
    previous_workflow: str = "",
    active_workflow: str = "",
    checkpointer: Any = None,
    thread_id: str = "",
) -> dict[str, Any]:
    graph, config, payload = await _prepare_run(
        user_id=user_id,
        session_id=session_id,
        packed_messages=packed_messages,
        forced_intent=forced_intent,
        tools=tools,
        previous_workflow=previous_workflow,
        active_workflow=active_workflow,
        checkpointer=checkpointer,
        thread_id=thread_id,
    )
    if isinstance(payload, dict) and payload.get("__hitl__"):
        snapshot = await graph.aget_state(config)
        packed = interrupt_payload(snapshot_interrupts(snapshot))
        return {
            "interrupted": True,
            "interrupt": packed,
            "answer": "",
            "intent": (snapshot.values or {}).get("intent") or "",
            "active_workflow": (snapshot.values or {}).get("active_workflow") or "",
            "sources": [],
            "meta": {},
        }
    if checkpointer is not None:
        result = await graph.ainvoke(payload, config=config, version="v2")
    else:
        result = graph.invoke(
            payload,
            config=trace_config("assistant", user_id=user_id, session_id=session_id),
        )
    values, interrupts = _unwrap_graph_result(result)
    if interrupts:
        return {
            "interrupted": True,
            "interrupt": interrupt_payload(interrupts),
            "answer": "",
            "intent": values.get("intent") or "",
            "active_workflow": values.get("active_workflow") or "",
            "sources": [],
            "meta": {},
        }
    return _result_payload(values, previous_workflow)


async def stream_assistant(
    *,
    user_id: int,
    session_id: str,
    packed_messages: list[dict[str, Any]],
    forced_intent: str | None = None,
    tools: list[Any] | None = None,
    previous_workflow: str = "",
    active_workflow: str = "",
    checkpointer: Any = None,
    thread_id: str = "",
) -> AsyncIterator[tuple[str, Any]]:
    graph, config, payload = await _prepare_run(
        user_id=user_id,
        session_id=session_id,
        packed_messages=packed_messages,
        forced_intent=forced_intent,
        tools=tools,
        previous_workflow=previous_workflow,
        active_workflow=active_workflow,
        checkpointer=checkpointer,
        thread_id=thread_id,
    )
    if isinstance(payload, dict) and payload.get("__hitl__"):
        snapshot = await graph.aget_state(config)
        yield ("interrupt", interrupt_payload(snapshot_interrupts(snapshot)))
        return
    hide_deltas = await should_hide_write_stream(
        packed_messages,
        user_id=user_id,
        forced_intent=forced_intent,
        previous_workflow=previous_workflow,
        active_workflow=active_workflow,
        session_id=session_id,
    )
    final: dict[str, Any] = {}
    streamed = False
    async for part in graph.astream(
        payload,
        config=config,
        stream_mode=["messages", "values"],
        subgraphs=True,
        version="v2",
    ):
        mode = part["type"]
        data = part["data"]
        namespace = part.get("ns") or ()
        if mode == "values" and isinstance(data, dict) and not namespace:
            final = data
            continue
        if mode != "messages" or hide_deltas:
            continue
        msg = data[0] if isinstance(data, tuple) else data
        # 子图 token 是 Chunk；父图收尾会再给一整段 AIMessage，已流过就丢掉避免重复
        if streamed and isinstance(msg, AIMessage) and not isinstance(msg, AIMessageChunk):
            continue
        text = visible_stream_text(msg)
        if text:
            streamed = True
            yield ("delta", text)
    snapshot = None
    if checkpointer is not None:
        snapshot = await graph.aget_state(config)
        if snapshot_interrupts(snapshot):
            yield ("interrupt", interrupt_payload(snapshot_interrupts(snapshot)))
            return
        if not final:
            final = dict(snapshot.values or {})
    result = _result_payload(final, previous_workflow)
    if not streamed and result["answer"]:
        yield ("delta", result["answer"])
    yield ("result", result)


async def resume_assistant(
    *,
    user_id: int,
    session_id: str,
    decisions: list[dict[str, Any]],
    tools: list[Any] | None = None,
    previous_workflow: str = "",
    checkpointer: Any = None,
    thread_id: str = "",
) -> dict[str, Any]:
    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    config = _graph_config(user_id, session_id, thread_id or session_id)
    result = await graph.ainvoke(
        Command(resume={"decisions": decisions}),
        config=config,
        version="v2",
    )
    values, interrupts = _unwrap_graph_result(result)
    if interrupts:
        return {
            "interrupted": True,
            "interrupt": interrupt_payload(interrupts),
            "answer": "",
            "intent": values.get("intent") or "",
            "active_workflow": values.get("active_workflow") or "",
            "sources": [],
            "meta": {},
        }
    return _result_payload(values, previous_workflow)


async def resume_assistant_stream(
    *,
    user_id: int,
    session_id: str,
    decisions: list[dict[str, Any]],
    tools: list[Any] | None = None,
    previous_workflow: str = "",
    checkpointer: Any = None,
    thread_id: str = "",
) -> AsyncIterator[tuple[str, Any]]:
    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    config = _graph_config(user_id, session_id, thread_id or session_id)
    final: dict[str, Any] = {}
    streamed = False
    async for part in graph.astream(
        Command(resume={"decisions": decisions}),
        config=config,
        stream_mode=["messages", "values"],
        subgraphs=True,
        version="v2",
    ):
        mode = part["type"]
        data = part["data"]
        namespace = part.get("ns") or ()
        if mode == "values" and isinstance(data, dict) and not namespace:
            final = data
            continue
        if mode != "messages":
            continue
        msg = data[0] if isinstance(data, tuple) else data
        if streamed and isinstance(msg, AIMessage) and not isinstance(msg, AIMessageChunk):
            continue
        text = visible_stream_text(msg)
        if text:
            streamed = True
            yield ("delta", text)
    snapshot = await graph.aget_state(config) if checkpointer is not None else None
    if snapshot is not None and snapshot_interrupts(snapshot):
        yield ("interrupt", interrupt_payload(snapshot_interrupts(snapshot)))
        return
    if snapshot is not None and not final:
        final = dict(snapshot.values or {})
    result = _result_payload(final, previous_workflow)
    if not streamed and result["answer"]:
        yield ("delta", result["answer"])
    yield ("result", result)


async def pending_interrupt(
    *,
    user_id: int,
    session_id: str,
    tools: list[Any] | None = None,
    checkpointer: Any = None,
    thread_id: str = "",
) -> dict[str, Any] | None:
    if checkpointer is None:
        return None
    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    config = _graph_config(user_id, session_id, thread_id or session_id)
    snapshot = await graph.aget_state(config)
    interrupts = snapshot_interrupts(snapshot)
    if not interrupts:
        return None
    return interrupt_payload(interrupts)
