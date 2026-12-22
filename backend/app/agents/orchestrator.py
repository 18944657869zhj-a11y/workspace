"""对话编排：Command 路由 + 专科 create_agent。组图留在这里，运行时见 runtime.py。"""

# runtime 每次运行提供当前请求工具和 saver，本文件把意图、预取节点与专科子图连成一张父图。
# 下游 query_flow 只读事实，write_flow 通过 guarded 工具暂停确认；父图本身不直接操作数据库。
from __future__ import annotations

import asyncio
from typing import Any, Sequence

from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from app.agents.call_ctx import bind_call, current_tools
from app.agents.catalog import SPECIALISTS, tools_for
from app.agents.observability.events import step
from app.agents.query_flow import make_load_node
from app.agents.runtime import last_user_text
from app.agents.safety.responses import LABEL_TEXT, NO_PENDING_TEXT, REFUSE_TEXT
from app.agents.specialist import init_specialist_agent
from app.agents.state import AssistantState
from app.agents.understanding.classify import INTENTS
from app.agents.understanding.resolver import IntentDecision, resolve_turn
from app.agents.write_detect import write_action
from app.agents.write_flow import last_write_draft, run_write
from app.agents.writes.contract import WRITE_TOOLS
from app.agents.writes.policy import is_ack_confirmation

# 按 checkpointer 对象 id 缓存已编译图，避免每轮重新 compile
# 图结构可复用，但当前用户工具不能复用；每轮 build 都会先重新 bind_call，再返回缓存图。
_GRAPH_CACHE: dict[int, Any] = {}


def _query_goto(intent: str) -> str:
    """需要预取的意图先跳 load_*，其余直接进专科节点。"""
    # 节点跳转完全由 SpecialistSpec.needs_load 决定，避免路由处另维护一份预取名单。
    spec = next((item for item in SPECIALISTS if item.intent == intent), None)
    if spec and spec.needs_load:
        return f"load_{intent}"
    return intent


def turn_decision(
    text: str,
    *,
    forced: str | None = None,
    previous_workflow: str = "",
    draft: dict[str, Any] | None = None,
    user_id: int = 0,
    session_id: str = "",
) -> IntentDecision:
    """本轮唯一意图决策：读取未完成写草稿后交给 understanding.resolver，一轮只判一次。"""
    # 这里的 draft 是追问阶段的 Redis 业务草稿，不等于 checkpoint 上尚未确认的 interrupt 卡。
    if draft is None and session_id:
        draft = last_write_draft(user_id, session_id)
    return resolve_turn(
        text,
        forced=forced,
        previous_workflow=previous_workflow,
        draft=draft,
    )


def turn_intent(
    text: str,
    *,
    forced: str | None = None,
    previous_workflow: str = "",
    user_id: int = 0,
    session_id: str = "",
) -> str:
    """兼容入口：返回意图字符串；新链路请用 turn_decision 拿完整决策。"""
    return turn_decision(
        text,
        forced=forced,
        previous_workflow=previous_workflow,
        user_id=user_id,
        session_id=session_id,
    ).intent


def _live_tool(template: BaseTool) -> BaseTool:
    """专科图里的工具是模板；真正调用时从本轮绑定的工具表里找同名同守卫版本。"""
    # 缓存图中的模板不持有用户数据库会话，真实执行延迟到当前请求的 ContextVar 工具表。
    guarded = bool((getattr(template, "metadata", None) or {}).get("guarded"))

    async def _invoke(**kwargs: Any) -> Any:
        for item in current_tools():
            # 名字之外还匹配 guarded 标记，防止专科需要确认卡时意外调到同名直写工具。
            same_guard = bool((getattr(item, "metadata", None) or {}).get("guarded")) == guarded
            if item.name == template.name and same_guard:
                return await item.ainvoke(kwargs)
        # 未绑定是图配置或调用上下文错误，不能静默返回空数据让模型继续编造。
        raise RuntimeError(f"tool not bound: {template.name}")

    # 保留模板参数模式和元数据，模型看到的工具契约不变，只替换底层执行委托。
    built = StructuredTool.from_function(
        coroutine=_invoke,
        name=template.name,
        description=template.description or template.name,
        args_schema=template.args_schema,
    )
    built.metadata = dict(template.metadata or {})
    return built


async def _route_node(state: AssistantState) -> Command[str]:
    """父图入口：读取本轮意图决策（缺省时才判定），写入状态后 Command 跳到对应节点。"""
    # active 优先于 previous，含糊跟进句应延续最近正在执行的专科。
    previous = state.get("active_workflow") or state.get("previous_workflow") or ""
    stored = state.get("intent_decision")
    decision = stored if isinstance(stored, dict) and stored.get("intent") in INTENTS else {}
    if not decision:
        # 直接调图或旧入口没有携带决策时才判一次；正常链路已在 prepare_run 判好并写入 state。
        import asyncio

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
    # step 事件仅在 debug_assistant 开启时通过 custom stream 推送。
    step("understand", intent=intent, source=str(decision.get("source") or ""))
    # 在跳转前同步调用上下文，load 节点和专科工具无需等待下一个节点重新绑定即可拿到新 intent。
    bind_call(state={**dict(state), "intent": intent, "active_workflow": intent})
    # Command 先到写闸门，由闸门决定强制写节点还是普通专科；previous 留作下一轮跟进参考。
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
    """确认句无待确认卡时的固定答复节点：不跑模型，避免编造写入失败原因。"""
    # 复用统一结果提取路径，回答由程序生成而非模型自由发挥。
    return {
        "messages": [AIMessage(content=NO_PENDING_TEXT)],
        "intent": "write_no_pending",
        "active_workflow": "write_no_pending",
    }


async def _write_node(state: AssistantState) -> dict[str, Any]:
    """确定性写节点：由程序调用 run_write 准备确认卡，确认后才落库。"""
    # 工具从本轮 ContextVar 取，保证用当前用户的数据库会话；状态直接透传父图共享键。
    from app.agents.call_ctx import current_tools

    return await run_write(dict(state), current_tools())


async def _write_gate_node(state: AssistantState) -> Command[str]:
    """写闸门：写意图命中就强制进写节点，不进专科 agent，杜绝模型自报「已记录」。"""
    text = last_user_text(state.get("messages") or [])
    intent = str(state.get("intent") or "")
    # 确认句在这里兜底：能到本节点说明 checkpointer 上没有待 resume 的 interrupt。
    if is_ack_confirmation(text) and intent in {"fridge_status", "meals", "profile", "meal_plan", "nutrition"}:
        return Command(goto="write_no_pending")
    action = write_action(intent, text)
    # 只有白名单写动作才强制走写节点；查询和未命中仍回专科正常回答。
    if action in WRITE_TOOLS:
        return Command(goto="write", update={"write_handled": False})
    return Command(goto=_query_goto(intent))


def _refuse_node(state: AssistantState) -> dict[str, Any]:
    """固定拒答节点：不调模型，直接返回医疗边界说明。"""
    # 固定 AIMessage 让运行时仍走统一的结果提取与账本保存，不需要专用返回协议。
    return {
        "messages": [AIMessage(content=REFUSE_TEXT)],
        "intent": "refuse_or_handoff",
        "active_workflow": "refuse_or_handoff",
    }


def _label_node(state: AssistantState) -> dict[str, Any]:
    """固定引导节点：配料表请用户去首页拍照入口。"""
    # 对话图没有图片输入通道，因此这里只导航，不构造虚假的视觉工具调用。
    return {
        "messages": [AIMessage(content=LABEL_TEXT)],
        "intent": "label",
        "active_workflow": "label",
    }


def _cache_key(checkpointer: Any) -> int:
    """无 checkpointer 时用 0；有则按对象身份缓存，测试里换 saver 会重新组图。"""
    # saver 会参与子图继承与编译，不能跨不同实例复用同一张已编译图。
    return id(checkpointer) if checkpointer is not None else 0


def build_assistant_graph(tools: Sequence[BaseTool] | None = None, checkpointer: Any = None):
    """组装父图：route →（可选 load_*）→ 专科 → END。有工具列表时才写入缓存。"""
    key = _cache_key(checkpointer)
    # 即使命中缓存也要刷新请求绑定，否则复用图会拿到上一位用户的工具实例。
    bind_call(tools=list(tools or []))
    cached = _GRAPH_CACHE.get(key)
    if cached is not None:
        return cached
    # 子图是否继承 saver 在编译前确定，运行中不能只靠 config 补出确认卡恢复能力。
    inherit = checkpointer is not None
    tool_list = list(tools or [])
    graph = StateGraph(AssistantState)
    # route 是唯一入口，先到写闸门再动态分派；写节点与无卡节点平级挂在闸门之后。
    graph.add_node("route", _route_node)
    graph.add_node("write_gate", _write_gate_node)
    graph.add_node("write", _write_node)
    graph.add_node("write_no_pending", _no_pending_node)
    for spec in SPECIALISTS:
        if spec.fixed:
            # label / refuse 不跑模型，用固定节点
            graph.add_node(spec.intent, _label_node if spec.intent == "label" else _refuse_node)
            continue
        graph.add_node(
            spec.intent,
            # 每个专科只拿到目录允许的 live tool 模板，权限裁剪发生在组图时。
            init_specialist_agent(
                f"{spec.intent}_agent",
                spec.prompt,
                [_live_tool(tool) for tool in tools_for(spec.intent, tool_list)],
                inherit_checkpointer=inherit,
            ),
        )
        if spec.needs_load:
            # 预取节点与专科一一对应，固定单向边保证事实先于回答进入共享 messages。
            graph.add_node(f"load_{spec.intent}", make_load_node(spec.intent))
            graph.add_edge(f"load_{spec.intent}", spec.intent)
    graph.add_edge(START, "route")
    for spec in SPECIALISTS:
        # 专科返回即结束父图；若内部触发 interrupt，会先由 saver 保留暂停点而不走到正常完成语义。
        graph.add_edge(spec.intent, END)
    # 写闸门的分派目标都要收敛到 END，避免写节点返回后图悬挂。
    graph.add_edge("write", END)
    graph.add_edge("write_no_pending", END)
    compiled = graph.compile(checkpointer=checkpointer) if checkpointer is not None else graph.compile()
    # 空工具图常用于直接调用或无工具测试，不缓存可避免它污染之后正常请求的同 saver 图。
    if tool_list:
        _GRAPH_CACHE[key] = compiled
    return compiled
