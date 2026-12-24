"""助手图运行时：checkpoint 续跑、流式可见文本、interrupt 打包。"""

# 上游 AssistantService 负责账本、上下文和工具构建，本模块调用 orchestrator 跑图并把结果交给接口层。
# 这里统一处理首次执行、确认续跑、流式事件和 checkpoint 清理，业务写操作仍由 write_flow 完成。
from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.errors import GraphInterrupt
from langgraph.types import Command, Interrupt

logger = logging.getLogger("assistant.runtime")

from app.agents.kernel.context import bind_call
from app.agents.kernel.result import (
    claimed_write_without_commit,
    last_ai_text,
    result_payload,
    sources_from_tools,
)
from app.agents.kernel.streams import buffer_write_turn, visible_stream_text
from app.agents.observability.ledger import ledger_for_result, publish_ledger, reset_turn_observability
from app.agents.safety.verifier import ground_answer
from app.agents.writes.contract import WRITE_TOOLS
from app.llm.trace import trace_config

# 兼容导出：结果提取/守卫/数值核验已迁至 kernel.result 与 safety.verifier，保留旧导入路径。
__all__ = [
    "bind_call",
    "claimed_write_without_commit",
    "ground_answer",
    "last_ai_text",
    "result_payload",
    "sources_from_tools",
    "visible_stream_text",
]


def last_user_text(messages: list[Any]) -> str:
    """从消息列表倒序取最后一条用户话；没有则返回空串。"""
    # 路由和写准备都以最新 HumanMessage 为本轮指令，忽略之后的工具或系统内部消息。
    for msg in reversed(messages or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


async def invoke_tool(tool: Any, args: dict[str, Any] | None = None) -> Any:
    """调用工具并把 JSON 字符串解析成对象；解析失败时包一层 raw，避免预取中断。"""
    # 工具协议允许返回字典或 JSON 字符串，这里收敛成预取/写流程都能处理的 Python 对象。
    raw = await tool.ainvoke(args or {})
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            # 非 JSON 文本仍保留给模型或日志，但不能假装解析成空事实。
            return {"raw": raw}
    return raw


def history_to_messages(history: list[dict[str, Any]]) -> list[BaseMessage]:
    """把账本里的 role/content 字典转成 LangChain 消息，供图输入。"""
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
    # 未知角色不进入图消息，防止账本扩展字段被误当成用户指令。
    return out


def checkpoint_incomplete(snapshot: Any) -> bool:
    """图还没跑完（next 非空）时返回 True，本轮应续跑而不是新开一轮。"""
    # next 是 saver 记录的待执行节点；调用方会先单独检查 interrupt，再处理其它未完成状态。
    nxt = getattr(snapshot, "next", None) or ()
    return bool(nxt)


def snapshot_interrupts(snapshot: Any) -> tuple[Any, ...]:
    """取出 checkpoint 上的 interrupt；有的版本挂在 snapshot，有的挂在 tasks。"""
    # 优先读取新版顶层位置，兼容旧版再展开各 task，统一返回元组便于序列化。
    items = tuple(getattr(snapshot, "interrupts", None) or ())
    if items:
        return items
    found: list[Any] = []
    for task in getattr(snapshot, "tasks", None) or ():
        found.extend(getattr(task, "interrupts", None) or ())
    return tuple(found)


def _jsonable(value: Any) -> Any:
    """把 interrupt 值收成可 JSON 序列化的结构，未知类型转字符串。"""
    # 确认卡可含嵌套草稿和 Pydantic/日期等对象，递归转换避免 SSE/响应序列化在最后一公里失败。
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


def _interrupts_from_exc(exc: BaseException) -> tuple[Any, ...]:
    """从穿透出来的 GraphInterrupt 里取 Interrupt 列表。

    正常情况下 LangGraph 会捕获 interrupt() 并写 checkpoint，这里只是兜底：
    当异常仍穿透到运行时层时，提取确认卡内容继续返回 interrupt 事件，而不是把
    GraphInterrupt 当普通异常报给前端。
    """
    found: list[Any] = []
    for arg in getattr(exc, "args", ()) or ():
        if isinstance(arg, Interrupt):
            found.append(arg)
        elif isinstance(arg, (list, tuple)):
            found.extend(item for item in arg if isinstance(item, Interrupt))
        elif hasattr(arg, "interrupts"):
            found.extend(getattr(arg, "interrupts") or ())
    return tuple(found)


async def _astream_parts(graph: Any, payload: Any, config: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    """包装 graph.astream：把穿透出来的 GraphInterrupt 转成中断帧。"""
    try:
        async for part in graph.astream(
            payload,
            config=config,
            stream_mode=["messages", "values", "custom"],
            subgraphs=True,
            version="v2",
        ):
            yield part
    except GraphInterrupt as exc:
        interrupts = _interrupts_from_exc(exc)
        logger.warning("GraphInterrupt 穿透到运行时层，按确认卡中断处理：%d 项", len(interrupts))
        yield {"type": "__interrupt__", "data": interrupts}


async def _snapshot_values(graph: Any, config: dict[str, Any]) -> dict[str, Any]:
    """尽量从 checkpoint 读取当前状态；无 saver 或读取失败时返回空字典。"""
    try:
        snapshot = await graph.aget_state(config)
        return dict(snapshot.values or {})
    except Exception:  # noqa: BLE001
        return {}


def interrupt_payload(interrupts: tuple[Any, ...] | list[Any]) -> dict[str, Any]:
    """把 LangGraph interrupt 收成前端确认卡：interrupts + action_requests。"""
    items = []
    for item in interrupts:
        # 保留 interrupt id 供前端对应暂停事件，value 则转成可序列化业务内容。
        value = getattr(item, "value", item)
        items.append({
            "id": str(getattr(item, "id", "") or ""),
            "value": _jsonable(value),
        })
    first = items[0]["value"] if items else {}
    requests = []
    if isinstance(first, dict):
        requests = list(first.get("action_requests") or [])
        # 旧格式可能直接把单条动作放在顶层
        # 兼容读取不改变新协议，前端始终能从 action_requests 获取统一列表。
        if not requests and first.get("name"):
            requests = [first]
    return {"interrupts": items, "action_requests": requests}


def unwrap_graph_result(result: Any) -> tuple[dict[str, Any], tuple[Any, ...]]:
    """v2 invoke 结果可能包一层 value/interrupts，这里拆成状态字典和中断列表。"""
    # 同时兼容 LangGraph 返回包装对象和普通状态字典，后续确认卡与结果提取无需关心版本外形。
    interrupts = tuple(getattr(result, "interrupts", None) or ())
    value = getattr(result, "value", result)
    if isinstance(value, dict):
        return value, interrupts
    return dict(value or {}), interrupts


def graph_config(user_id: int, session_id: str, thread_id: str) -> dict[str, Any]:
    """组装图运行配置：观测 trace + checkpoint 用的 thread_id。"""
    # trace 负责观测，configurable.thread_id 负责恢复状态；两者都带用户会话语境但用途不同。
    config = dict(trace_config("assistant", user_id=user_id, session_id=session_id) or {})
    config["configurable"] = {"thread_id": thread_id}
    return config


def _last_packed_user(packed_messages: list[dict[str, Any]]) -> str:
    """从已打包的模型上下文里取最后一条用户话。"""
    # 使用打包后的末条用户话，可与 rewrite 后的实际图输入保持一致。
    for item in reversed(packed_messages or []):
        if item.get("role") == "user":
            return str(item.get("content") or "")
    return ""


def _tool_call_names(msg: Any) -> list[str]:
    """从消息分片里取工具调用名；AIMessageChunk 只在首个分片带 name。"""
    names: list[str] = []
    for tc in getattr(msg, "tool_calls", None) or []:
        if isinstance(tc, dict) and tc.get("name"):
            names.append(str(tc["name"]))
    for tc in getattr(msg, "tool_call_chunks", None) or []:
        if isinstance(tc, dict) and tc.get("name"):
            names.append(str(tc["name"]))
    return names


async def prepare_run(
    *,
    user_id: int,
    session_id: str,
    packed_messages: list[dict[str, Any]],
    tools: list[Any] | None,
    previous_workflow: str,
    active_workflow: str,
    checkpointer: Any,
    thread_id: str,
    rewrite_meta: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any], dict[str, Any] | None]:
    """准备本轮运行：绑工具、组图；若 checkpoint 上有确认卡或未跑完，返回续跑信号。"""
    reset_turn_observability()
    # 在组图前绑定当前请求，保证即使命中已编译图缓存，live tool 也使用本次用户会话。
    bind_call(
        tools=list(tools or []),
        state={
            "user_id": user_id,
            "session_id": session_id,
            "active_workflow": active_workflow or "",
            "previous_workflow": previous_workflow or "",
        },
    )
    from app.agents.orchestrator import build_assistant_graph

    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    # thread_id 缺省时退化为 session_id，正常服务层会传入 user_id:session_id 形式的隔离键。
    config = graph_config(user_id, session_id, thread_id or session_id)
    if checkpointer is not None:
        # 新输入前先检查 saver，未处理的确认卡拥有最高优先级，不能被新消息覆盖。
        snapshot = await graph.aget_state(config)
        if snapshot_interrupts(snapshot):
            # 上一轮确认卡还没处理，本轮不能当新对话开跑
            # __hitl__ 只是运行时内部信号，调用方会从 snapshot 读取并返回真实确认卡。
            return graph, config, {"__hitl__": True}
        if checkpoint_incomplete(snapshot):
            # payload=None 表示从 checkpoint 续跑，不重新灌 messages
            # 非 interrupt 的未完成图也从断点继续，避免重复执行已完成的工具或节点。
            return graph, config, None
        if snapshot.values:
            # 上一轮已结束，清掉旧 thread，避免新消息叠在旧状态上
            # 只有已完成状态才清理；确认卡和其它暂停状态已在上面提前返回。
            await checkpointer.adelete_thread(config["configurable"]["thread_id"])
    previous = active_workflow or previous_workflow or ""
    payload = {
        # packed_messages 包含系统安全约束、摘要和最近窗口，转换后作为一轮新的图输入。
        "messages": history_to_messages(packed_messages),
        "user_id": user_id,
        "session_id": session_id,
        "active_workflow": active_workflow or "",
        "previous_workflow": previous_workflow or "",
        "rewrite": rewrite_meta or {"changed": False, "ms": 0},
    }
    # 再绑完整 payload，保证首个 load/专科工具能读取与图一致的 user/session/intent 状态。
    bind_call(state=payload)
    return graph, config, payload


def _publish_interrupt_ledger(values: dict[str, Any]) -> None:
    """确认卡中断路径也产出账本（日志 + Langfuse metadata），不改对外返回形状。"""
    try:
        ledger = ledger_for_result(dict(values or {}))
        publish_ledger(ledger)
    except Exception:  # noqa: BLE001
        pass


def _interrupted(values: dict[str, Any], interrupts: tuple[Any, ...]) -> dict[str, Any]:
    """非流式接口遇到确认卡时的统一返回：interrupted=True，answer 留空。"""
    _publish_interrupt_ledger(values)
    # 暂停不是已完成回答，因而不写 answer、不附旧引用；服务层也不会把确认卡当作普通回合收尾。
    return {
        "interrupted": True,
        "interrupt": interrupt_payload(interrupts),
        "answer": "",
        "intent": values.get("intent") or "",
        "active_workflow": values.get("active_workflow") or "",
        "sources": [],
        "meta": {},
    }


async def run_assistant(
    *,
    user_id: int,
    session_id: str,
    packed_messages: list[dict[str, Any]],
    tools: list[Any] | None = None,
    previous_workflow: str = "",
    active_workflow: str = "",
    checkpointer: Any = None,
    thread_id: str = "",
    rewrite_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """非流式跑一轮助手：可能直接返回确认卡，否则返回最终回答。"""
    # prepare_run 的三类 payload 分别是新输入、从 checkpoint 续跑的 None、已有 HITL 的内部信号。
    graph, config, payload = await prepare_run(
        user_id=user_id,
        session_id=session_id,
        packed_messages=packed_messages,
        tools=tools,
        previous_workflow=previous_workflow,
        active_workflow=active_workflow,
        checkpointer=checkpointer,
        thread_id=thread_id,
        rewrite_meta=rewrite_meta,
    )
    if isinstance(payload, dict) and payload.get("__hitl__"):
        # 已存在确认卡时只重发卡片，不再次 ainvoke，防止用户的新消息被混入暂停图。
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
    try:
        if checkpointer is not None:
            # v2 包装由 unwrap_graph_result 兼容处理，interrupt 与正常状态走不同返回。
            result = await graph.ainvoke(payload, config=config, version="v2")
        else:
            # 无 saver 时走同步 invoke，测试和本地无 checkpoint 场景用
            # 无 checkpoint 就没有跨轮确认恢复能力，适用于不需要 HITL 的轻量调用场景。
            result = graph.invoke(
                payload,
                config=trace_config("assistant", user_id=user_id, session_id=session_id),
            )
    except GraphInterrupt as exc:
        interrupts = _interrupts_from_exc(exc)
        if not interrupts:
            raise
        logger.warning("GraphInterrupt 穿透到运行时层，按确认卡中断处理：%d 项", len(interrupts))
        values = await _snapshot_values(graph, config) if checkpointer is not None else {}
        return _interrupted(values, interrupts)
    values, interrupts = unwrap_graph_result(result)
    if interrupts:
        # 本次执行新产生的确认卡直接返回，不提取中间 AI 文本作为最终回答。
        return _interrupted(values, interrupts)
    return result_payload(values, previous_workflow)


async def stream_assistant(
    *,
    user_id: int,
    session_id: str,
    packed_messages: list[dict[str, Any]],
    tools: list[Any] | None = None,
    previous_workflow: str = "",
    active_workflow: str = "",
    checkpointer: Any = None,
    thread_id: str = "",
    rewrite_meta: dict[str, Any] | None = None,
) -> AsyncIterator[tuple[str, Any]]:
    """流式跑一轮：先可能吐 interrupt，再吐 delta，最后吐 result。"""
    # 事件协议由运行时固定为 interrupt/delta/result，AssistantService 再转换成对应 SSE 事件。
    graph, config, payload = await prepare_run(
        user_id=user_id,
        session_id=session_id,
        packed_messages=packed_messages,
        tools=tools,
        previous_workflow=previous_workflow,
        active_workflow=active_workflow,
        checkpointer=checkpointer,
        thread_id=thread_id,
        rewrite_meta=rewrite_meta,
    )
    if isinstance(payload, dict) and payload.get("__hitl__"):
        # 待确认会话只推 interrupt 并结束，不发送 result，避免上层把空答案写入账本。
        snapshot = await graph.aget_state(config)
        yield ("interrupt", interrupt_payload(snapshot_interrupts(snapshot)))
        return
    # 缓冲判定按 9.2 节时机：从父图 values 取 understand 产出的 decision 后再算，不在流启动时判定。
    # decision 到达前暂存正文（正常链路 understand 不产正文，agent 首字前 decision 已就绪）。
    decision: dict[str, Any] | None = None
    buffer_mode = False
    buffer_decided = False
    user_text = _last_packed_user(packed_messages)
    final: dict[str, Any] = {}
    # streamed 用于全文去重和末尾补发，final 只接受父图最终 values。
    streamed = False
    # 缓冲态：pending 暂存当前轮文本；遇到 guarded 写工具调用则整轮丢弃，只发确认卡。
    pending: list[str] = []
    round_names: set[str] = set()
    discard_round = False
    round_chunked = False
    emitted_any = False
    prelude_leaked = False
    leaked_interrupts: tuple[Any, ...] | None = None
    async for part in _astream_parts(graph, payload, config):
        if part.get("type") == "__interrupt__":
            leaked_interrupts = tuple(part.get("data") or ())
            break
        mode = part["type"]
        data = part["data"]
        # subgraphs=True 会带命名空间，只有空 ns 的 values 才代表父图状态。
        namespace = part.get("ns") or ()
        # 只收父图 values，子图 values 不当最终状态
        if mode == "values" and isinstance(data, dict) and not namespace:
            final = data
            stored = data.get("intent_decision")
            if not buffer_decided and isinstance(stored, dict) and stored.get("intent"):
                decision = stored
                buffer_mode = buffer_write_turn(decision, user_text)
                buffer_decided = True
                # 非写轮：把决策到达前暂存的正文立即 flush，用户无感
                if not buffer_mode and pending:
                    streamed = True
                    emitted_any = True
                    yield ("delta", "".join(pending))
                    pending.clear()
                    round_names.clear()
                    discard_round = False
                    round_chunked = False
            continue
        if mode == "custom":
            # step 事件（debug_assistant 开启时才会由节点发出）
            yield ("step", data)
            continue
        if mode != "messages":
            continue
        # messages 模式可能返回 (message, metadata)，正文始终是首项。
        msg = data[0] if isinstance(data, tuple) else data
        tool_names = _tool_call_names(msg)
        if not buffer_decided:
            # decision 未到（极少见）先暂存，决策到达后按 buffer_mode 决定 flush 或继续缓冲。
            if tool_names:
                round_names.update(tool_names)
                if any(name in WRITE_TOOLS for name in round_names) and emitted_any:
                    prelude_leaked = True
                continue
            if isinstance(msg, ToolMessage):
                continue
            if isinstance(msg, AIMessage) and not isinstance(msg, AIMessageChunk):
                if not round_chunked:
                    full = visible_stream_text(msg)
                    if full:
                        pending.append(full)
                round_chunked = False
                continue
            chunk = visible_stream_text(msg)
            if chunk:
                if isinstance(msg, AIMessageChunk):
                    round_chunked = True
                pending.append(chunk)
            continue
        if buffer_mode:
            if tool_names:
                round_names.update(tool_names)
                if any(name in WRITE_TOOLS for name in round_names):
                    # 出现 guarded 写工具调用：该轮缓冲作废，只等确认卡/追问
                    discard_round = True
                    pending.clear()
                    if emitted_any:
                        prelude_leaked = True
                # 完整 AIMessage（非 chunk）标志该轮模型输出结束
                if not isinstance(msg, AIMessageChunk):
                    if not discard_round and pending:
                        streamed = True
                        emitted_any = True
                        yield ("delta", "".join(pending))
                    pending.clear()
                    round_names.clear()
                    discard_round = False
                    round_chunked = False
                continue
            if isinstance(msg, ToolMessage):
                continue
            if isinstance(msg, AIMessage) and not isinstance(msg, AIMessageChunk):
                # 完整 AIMessage 结束最终回答轮：未收过分片时补记全文，避免重复
                if not round_chunked and not discard_round:
                    full = visible_stream_text(msg)
                    if full:
                        pending.append(full)
                round_chunked = False
                continue
            chunk = visible_stream_text(msg)
            if chunk and not discard_round:
                if isinstance(msg, AIMessageChunk):
                    round_chunked = True
                pending.append(chunk)
            continue
        # 非写轮次：直接流式透传；若随后仍出现 guarded 写调用，则计 prelude_leaked 指标。
        if tool_names and any(name in WRITE_TOOLS for name in tool_names) and emitted_any:
            prelude_leaked = True
        # 已经推过增量后，完整 AIMessage 再来一遍会重复，丢掉
        # AIMessageChunk 可持续推送，完整 AIMessage 只在没有增量时作为候选正文。
        if streamed and isinstance(msg, AIMessage) and not isinstance(msg, AIMessageChunk):
            continue
        text = visible_stream_text(msg)
        if text:
            streamed = True
            emitted_any = True
            yield ("delta", text)
    if leaked_interrupts:
        # 异常穿透路径也要丢缓冲并保持与正常 interrupt 相同的事件协议。
        pending.clear()
        values = final
        if checkpointer is not None:
            snap_values = await _snapshot_values(graph, config)
            if snap_values:
                values = snap_values
        _publish_interrupt_ledger(values)
        yield ("interrupt", interrupt_payload(leaked_interrupts))
        return
    snapshot = None
    if checkpointer is not None:
        # 流结束后以 saver 为准确认是否出现 interrupt，因为写节点可能没有任何可见 delta。
        snapshot = await graph.aget_state(config)
        if snapshot_interrupts(snapshot):
            # 确认卡优先：缓冲中的写前文案一律丢弃，不向前端泄露
            pending.clear()
            _publish_interrupt_ledger(final or dict(snapshot.values or {}))
            yield ("interrupt", interrupt_payload(snapshot_interrupts(snapshot)))
            return
        if not final:
            # 某些执行路径只保存状态而未发父图 values，可从 snapshot 补齐最终结果。
            final = dict(snapshot.values or {})
    if pending:
        streamed = True
        emitted_any = True
        yield ("delta", "".join(pending))
        pending.clear()
    result = result_payload(final, previous_workflow, prelude_leaked=prelude_leaked)
    if not streamed and result["answer"]:
        # 全程没吐出增量时，把最终回答补成一条 delta，前端才有字
        # 这也覆盖写轮缓冲被整轮丢弃后的最终追问/提交结果。
        yield ("delta", result["answer"])
    # result 永远最后发送，供服务层统一落账本和更新工作流字段。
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
    """用户确认/取消/编辑确认卡后，用 Command(resume) 续跑图。"""
    reset_turn_observability()
    # 续跑仍绑定当前请求的新工具实例，原始写工具会使用本次数据库会话执行。
    bind_call(tools=list(tools or []), state={"user_id": user_id, "session_id": session_id})
    from app.agents.orchestrator import build_assistant_graph

    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    config = graph_config(user_id, session_id, thread_id or session_id)
    # 不灌入新 HumanMessage，decisions 只恢复 interrupt 暂停点，保证确认的是原先那张卡。
    try:
        result = await graph.ainvoke(
            Command(resume={"decisions": decisions}),
            config=config,
            version="v2",
        )
    except GraphInterrupt as exc:
        interrupts = _interrupts_from_exc(exc)
        if not interrupts:
            raise
        logger.warning("GraphInterrupt 穿透到运行时层，按确认卡中断处理：%d 项", len(interrupts))
        values = await _snapshot_values(graph, config) if checkpointer is not None else {}
        return _interrupted(values, interrupts)
    values, interrupts = unwrap_graph_result(result)
    # 一个流程允许再次 interrupt，例如后续节点仍需确认，不能强行当作完成。
    if interrupts:
        return _interrupted(values, interrupts)
    return result_payload(values, previous_workflow)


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
    """流式续跑确认卡：确认后的回答按 delta 推，若再次中断则吐 interrupt。"""
    reset_turn_observability()
    # 与新回合流式不同，这里以 Command(resume) 为唯一输入，不重新做意图路由或上下文打包。
    bind_call(tools=list(tools or []), state={"user_id": user_id, "session_id": session_id})
    from app.agents.orchestrator import build_assistant_graph

    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    config = graph_config(user_id, session_id, thread_id or session_id)
    final: dict[str, Any] = {}
    streamed = False
    leaked_interrupts: tuple[Any, ...] | None = None
    async for part in _astream_parts(graph, Command(resume={"decisions": decisions}), config):
        if part.get("type") == "__interrupt__":
            leaked_interrupts = tuple(part.get("data") or ())
            break
        mode = part["type"]
        data = part["data"]
        namespace = part.get("ns") or ()
        # 与普通流式使用同一父图状态筛选规则，子图 values 不会提前触发账本收尾。
        if mode == "values" and isinstance(data, dict) and not namespace:
            final = data
            continue
        if mode == "custom":
            yield ("step", data)
            continue
        if mode != "messages":
            continue
        msg = data[0] if isinstance(data, tuple) else data
        # 续跑后的正文允许推送，因为用户已完成确认；仍按 chunk/全文规则去重。
        if streamed and isinstance(msg, AIMessage) and not isinstance(msg, AIMessageChunk):
            continue
        text = visible_stream_text(msg)
        if text:
            streamed = True
            yield ("delta", text)
    if leaked_interrupts:
        values = final
        if checkpointer is not None:
            snap_values = await _snapshot_values(graph, config)
            if snap_values:
                values = snap_values
        _publish_interrupt_ledger(values)
        yield ("interrupt", interrupt_payload(leaked_interrupts))
        return
    snapshot = await graph.aget_state(config) if checkpointer is not None else None
    if snapshot is not None and snapshot_interrupts(snapshot):
        # 再次暂停时不发送 result，等待新的 decisions 继续恢复。
        _publish_interrupt_ledger(final or dict(snapshot.values or {}))
        yield ("interrupt", interrupt_payload(snapshot_interrupts(snapshot)))
        return
    if snapshot is not None and not final:
        final = dict(snapshot.values or {})
    result = result_payload(final, previous_workflow)
    # 无增量时补最终正文，确保取消、失败或固定成功文案也能被前端看到。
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
    """查询当前会话是否还有未处理的确认卡；没有 saver 或没有中断则返回 None。"""
    # 没有 checkpoint 就不可能跨请求保存确认卡，直接返回 None。
    if checkpointer is None:
        return None
    # 绑定当前工具以兼容组图与缓存访问，本函数只读状态，不执行任何节点或工具。
    bind_call(tools=list(tools or []), state={"user_id": user_id, "session_id": session_id})
    from app.agents.orchestrator import build_assistant_graph

    graph = build_assistant_graph(tools, checkpointer=checkpointer)
    config = graph_config(user_id, session_id, thread_id or session_id)
    # aget_state 不推进图，仅把已保存 interrupt 打包给服务层进一步补充业务展示信息。
    snapshot = await graph.aget_state(config)
    interrupts = snapshot_interrupts(snapshot)
    if not interrupts:
        return None
    return interrupt_payload(interrupts)
