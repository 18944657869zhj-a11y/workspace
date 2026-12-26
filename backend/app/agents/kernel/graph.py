"""单 agent 图装配与节点实现：understand → safety_gate → prefetch → write_exec / agent_model ⇄ agent_tools → END。

写轮确认提交后不直接结束，把 committed 工具结果交给专科模型做总结。

图只编译一次并按 checkpointer 复用；工具不在编译期绑定，节点每轮从 ContextVar 现取当前用户工具。
顶层编排入口见 orchestrator.py。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agents.kernel.context import bind_call, current_tools
from app.agents.kernel.state import AssistantState
from app.agents.observability.events import step
from app.agents.safety.responses import LABEL_TEXT, NO_PENDING_TEXT, REFUSE_TEXT, UNDERSTAND_FAILED_TEXT
from app.agents.skills.loader import system_prompt
from app.agents.skills.prefetch import load_intent_facts
from app.agents.skills.registry import SKILL_BY_INTENT, tools_for
from app.agents.observability.spans import annotate, span, trace_parent_from_config
from app.agents.understanding.resolver import IntentDecision, resolve_turn
from app.agents.writes.flow import last_write_draft
from app.agents.understanding.understand import WRITE_ACTIONS
from app.agents.writes.policy import is_ack_confirmation
from app.core.config import get_settings

# 已编译图缓存：新/旧图分开，key = (mode, checkpointer 对象 id)。图不持有用户工具。
GRAPH_CACHE: dict[Any, Any] = {}


def _cache_key(mode: str, checkpointer: Any) -> tuple[str, int]:
    # saver 参与编译与检查点命名空间，不能跨不同 saver 实例复用同一张已编译图。
    return (mode, id(checkpointer) if checkpointer is not None else 0)


def _last_user_text(messages: list[Any]) -> str:
    """从消息列表倒序取最后一条用户话；没有则返回空串。"""
    for msg in reversed(messages or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


def _history_from_messages(messages: list[Any]) -> list[dict[str, Any]]:
    """把图消息收成理解模型可用的近几轮问答，不含本轮最后一句用户话。"""
    rows: list[dict[str, Any]] = []
    for msg in messages or []:
        if isinstance(msg, HumanMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            rows.append({"role": "user", "content": content})
        elif isinstance(msg, AIMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            if content:
                rows.append({"role": "assistant", "content": content})
    if rows and rows[-1].get("role") == "user":
        rows = rows[:-1]
    return rows


def turn_decision(
    text: str,
    *,
    previous_workflow: str = "",
    draft: dict[str, Any] | None = None,
    user_id: int = 0,
    session_id: str = "",
    history: list[dict[str, Any]] | None = None,
) -> IntentDecision:
    """本轮唯一意图决策：读取未完成写草稿后交给 understanding.resolver，一轮只判一次。"""
    if draft is None and session_id:
        draft = last_write_draft(user_id, session_id)
    return resolve_turn(
        text,
        previous_workflow=previous_workflow,
        draft=draft,
        history=history,
    )


def _with_trace_parent(fn):
    """节点入口：把当前 LangGraph 节点 span 的 OTel context 挂到上下文，供节点内手工 span 作父级。"""

    async def wrapper(state, config=None):
        with trace_parent_from_config(config):
            return await fn(state)

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@_with_trace_parent
async def understand_node(state: AssistantState) -> dict[str, Any]:
    """理解入口：全图唯一一次意图判定，结果写入 state.intent_decision 供下游只读。"""
    previous = str(state.get("active_workflow") or state.get("previous_workflow") or "")
    messages = list(state.get("messages") or [])
    text = _last_user_text(messages)
    history = _history_from_messages(messages)
    # 理解含同步主模型调用，放到线程里避免堵住事件循环。
    with span("assistant.understand") as sp:
        computed = await asyncio.to_thread(
            turn_decision,
            text,
            previous_workflow=previous,
            user_id=int(state.get("user_id") or 0),
            session_id=str(state.get("session_id") or ""),
            history=history,
        )
        decision = computed.to_dict()
        annotate(
            sp,
            {
                "intent": decision.get("intent"),
                "source": decision.get("source"),
                "confidence": decision.get("confidence"),
                "degraded": decision.get("degraded"),
            },
        )
    intent = str(decision["intent"])
    step("understand", intent=intent, source=str(decision.get("source") or ""))
    bind_call(tools=None, state={**dict(state), "intent": intent, "active_workflow": intent})
    return {
        "previous_workflow": previous,
        "active_workflow": intent,
        "intent": intent,
        "intent_decision": decision,
        "user_text": text,
    }


@_with_trace_parent
async def safety_gate_node(state: AssistantState) -> Command:
    """安全闸门：固定响应（医疗拒答/配料表/无卡确认句）不进入模型，其余放行。"""
    intent = str(state.get("intent") or "")
    spec = SKILL_BY_INTENT.get(intent)
    decision = state.get("intent_decision") or {}
    if decision.get("understand_failed") or str(decision.get("reason") or "") == "understand_failed":
        return Command(update={"messages": [AIMessage(content=UNDERSTAND_FAILED_TEXT)]}, goto=END)
    if spec is not None and spec.fixed_response:
        text = REFUSE_TEXT if spec.fixed_response == "refuse_or_handoff" else LABEL_TEXT
        return Command(update={"messages": [AIMessage(content=text)]}, goto=END)
    text = _last_user_text(list(state.get("messages") or []))
    # 确认句兜底：能到本节点说明 checkpointer 上没有待 resume 的 interrupt。
    if is_ack_confirmation(text):
        return Command(update={"messages": [AIMessage(content=NO_PENDING_TEXT)]}, goto=END)
    if spec is not None and spec.prefetch:
        return Command(goto="prefetch")
    if _write_tool_name(state):
        return Command(goto="write_exec")
    return Command(goto="agent_model")


@_with_trace_parent
async def prefetch_node(state: AssistantState) -> dict[str, Any]:
    """声明式预取：按技能注册表取本轮事实，结果并入共享 messages。"""
    intent = str(state.get("intent") or "")
    tools = current_tools_list()
    # 预取工具从会话上下文取 user_id，必须先把本轮 state 绑上。
    bind_call(state=dict(state), tools=tools)
    spec = SKILL_BY_INTENT.get(intent)
    step("prefetch", intent=intent)
    tool_names = [step_item.tool for step_item in (spec.prefetch if spec else ())]
    prefetch_started = time.perf_counter()
    with span(f"assistant.prefetch.{intent}", tools=tool_names) as sp:
        out = await load_intent_facts(intent, state, tools)
        annotate(sp, {"ok": True})
    prefetch_meta = {
        "tools": tool_names,
        "ok": True,
        "ms": int(round((time.perf_counter() - prefetch_started) * 1000)),
    }
    return {**out, "prefetch": prefetch_meta}


@_with_trace_parent
async def agent_model_node(state: AssistantState) -> dict[str, Any]:
    """单 agent 模型节点：按 intent 取技能 prompt 与工具白名单，现取本轮工具后 bind_tools。"""
    intent = str(state.get("intent") or "")
    all_tools = current_tools_list()
    tools = tools_for(intent, all_tools, allow_write=False)
    bind_call(state=dict(state), tools=all_tools)
    skill_tools = [tool.name for tool in tools]
    rounds = int(state.get("agent_rounds") or 0)
    max_rounds = max(1, int(get_settings().agent_max_rounds))
    if rounds >= max_rounds:
        # 轮次上限生效：直接给收尾文案，不再继续调用模型或工具。
        return {
            "messages": [AIMessage(content="本轮工具调用次数已达上限，我先停在这里，你可以继续补充需求。")],
            "skill_tools": skill_tools,
        }
    from app.agents.orchestrator import get_chat_model

    model = get_chat_model()
    if tools:
        model = model.bind_tools(tools)
    prompt = system_prompt(intent)
    history = list(state.get("messages") or [])
    # 确认提交后专科原先被要求「不要声称已改完」；这里允许按真实工具结果总结。
    if _committed_write_this_turn(history):
        prompt = f"{prompt}\n{_WRITE_SUMMARY}" if prompt else _WRITE_SUMMARY
    messages: list[Any] = ([SystemMessage(content=prompt)] if prompt else []) + history
    step("agent", intent=intent, round=rounds + 1)
    model_started = time.perf_counter()
    response = await model.ainvoke(messages)
    elapsed = int(round((time.perf_counter() - model_started) * 1000))
    return {
        "messages": [response],
        "agent_rounds": rounds + 1,
        "agent_ms": int(state.get("agent_ms") or 0) + elapsed,
        "skill_tools": skill_tools,
    }


def _record_metric(name: str, value: int = 1) -> None:
    try:
        from app.agents.observability import metrics

        metrics.record(name, value)
    except Exception:  # noqa: BLE001
        pass


def _record_tool(name: str, guarded: bool) -> None:
    _record_metric(f"tool.hit.{name or 'unknown'}")
    if guarded:
        _record_metric("tool.guarded")


@_with_trace_parent
async def agent_tools_node(state: AssistantState) -> dict[str, Any]:
    """工具节点：入口硬性刷新本轮 state/tools，逐个执行 tool_call 并生成 ToolMessage。"""
    tools = current_tools_list()
    # 硬性前置：已退出 agent_model 的上下文，不能指望 ContextVar 还指向本轮 state 与工具。
    bind_call(state=dict(state), tools=tools)
    messages = list(state.get("messages") or [])
    last = messages[-1] if messages else None
    calls = list(getattr(last, "tool_calls", None) or [])
    allowed = {tool.name: tool for tool in tools_for(str(state.get("intent") or ""), tools, allow_write=False)}
    results: list[ToolMessage] = []
    call_log = list(state.get("agent_tool_calls") or [])
    tools_started = time.perf_counter()
    for call in calls:
        name = str(call.get("name") or "")
        raw_args = call.get("args")
        args = raw_args if isinstance(raw_args, dict) else {}
        call_id = str(call.get("id") or "")
        tool = allowed.get(name)
        guarded = bool((getattr(tool, "metadata", None) or {}).get("guarded")) if tool else False
        step("tool", name=name, guarded=guarded)
        _record_tool(name, guarded)
        with span(f"assistant.tool.{name or 'unknown'}", guarded=guarded) as sp:
            ok = True
            if tool is None:
                ok = False
                content = json.dumps({"error": f"工具不可用: {name}"}, ensure_ascii=False)
            else:
                try:
                    raw = await tool.ainvoke(args)
                    content = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str)
                except GraphInterrupt:
                    # interrupt 必须冒泡给 LangGraph 暂停保存 checkpoint，不能被吞成错误 ToolMessage。
                    raise
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    _record_metric("tool.error")
                    content = json.dumps({"error": str(exc)}, ensure_ascii=False, default=str)
            annotate(sp, {"ok": ok})
        results.append(ToolMessage(content=content, name=name, tool_call_id=call_id))
        call_log.append({"name": name, "guarded": guarded})
    elapsed = int(round((time.perf_counter() - tools_started) * 1000))
    return {
        "messages": results,
        "agent_tool_calls": call_log,
        "agent_ms": int(state.get("agent_ms") or 0) + elapsed,
    }


def current_tools_list() -> list[Any]:
    """读当前调用绑定的工具列表；独立函数便于测试替换 ContextVar 来源。"""
    return current_tools()


def _write_tool_name(state: AssistantState) -> str:
    """写轮动作名：只读本轮理解结果，不再用关键词规则分流。"""
    decision = state.get("intent_decision") or {}
    action = str(decision.get("write_action") or decision.get("write_hint") or "")
    return action if action in WRITE_ACTIONS else ""


def _after_prefetch(state: AssistantState) -> str:
    return "write_exec" if _write_tool_name(state) else "agent_model"


_WRITE_SUMMARY = (
    "用户已经确认并完成写入。根据工具结果里 committed 为 true 的那条，"
    "用一两句话告诉用户实际改了什么。写入前查到的数据可能已过期。"
    "不要再改数据，也不要编造结果里没有的变化。"
)


def _committed_write_this_turn(messages: list[Any]) -> bool:
    """本轮确认已落库：write_exec 的 committed ToolMessage 出现在最后一条用户话之后。"""
    for msg in reversed(messages or []):
        if isinstance(msg, HumanMessage):
            return False
        if isinstance(msg, ToolMessage) and str(getattr(msg, "tool_call_id", "") or "") == "write-exec":
            raw = msg.content if isinstance(msg.content, str) else str(msg.content)
            try:
                data = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                return False
            return isinstance(data, dict) and data.get("committed") is True
    return False


def _after_write(state: AssistantState) -> str:
    return "agent_model" if _committed_write_this_turn(list(state.get("messages") or [])) else END


@_with_trace_parent
async def write_exec_node(state: AssistantState) -> dict[str, Any]:
    """写轮不经过专科模型：直接走确认卡流程，避免模型只口头说已弹卡。"""
    tools = current_tools_list()
    bind_call(state=dict(state), tools=tools)
    action = _write_tool_name(state)
    from app.agents.writes.flow import invoke_guarded_write

    raw = await invoke_guarded_write(action, dict(state), tools)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = {"message": raw}
    tool = ToolMessage(content=raw, name=action, tool_call_id="write-exec")
    if data.get("committed") is True:
        # 提交证据留给守卫；用户可见说明交给随后的专科模型总结。
        return {"messages": [tool], "write_handled": True}
    message = str(data.get("message") or "") or "这项修改还没有完成。"
    return {
        "messages": [tool, AIMessage(content=message)],
        "write_handled": True,
    }


def _after_model(state: AssistantState) -> str:
    messages = list(state.get("messages") or [])
    last = messages[-1] if messages else None
    if isinstance(last, AIMessage) and getattr(last, "tool_calls", None):
        return "agent_tools"
    return END


def build_graph(tools: list[BaseTool] | None = None, checkpointer: Any = None):
    """组装单 agent 图；按 saver 缓存，缓存命中也要刷新本轮工具绑定。"""
    bind_call(tools=list(tools or []))
    key = _cache_key("agent", checkpointer)
    cached = GRAPH_CACHE.get(key)
    if cached is not None:
        return cached
    graph = StateGraph(AssistantState)
    graph.add_node("understand", understand_node)
    graph.add_node("safety_gate", safety_gate_node)
    graph.add_node("prefetch", prefetch_node)
    graph.add_node("write_exec", write_exec_node)
    graph.add_node("agent_model", agent_model_node)
    graph.add_node("agent_tools", agent_tools_node)
    graph.add_edge(START, "understand")
    graph.add_edge("understand", "safety_gate")
    graph.add_conditional_edges(
        "prefetch", _after_prefetch, {"write_exec": "write_exec", "agent_model": "agent_model"}
    )
    graph.add_conditional_edges(
        "write_exec", _after_write, {"agent_model": "agent_model", END: END}
    )
    graph.add_conditional_edges(
        "agent_model", _after_model, {"agent_tools": "agent_tools", END: END}
    )
    graph.add_edge("agent_tools", "agent_model")
    compiled = graph.compile(checkpointer=checkpointer) if checkpointer is not None else graph.compile()
    # 空工具图常用于直接调用或无工具测试，不缓存可避免污染之后同 saver 的正常请求。
    if tools:
        GRAPH_CACHE[key] = compiled
    return compiled
