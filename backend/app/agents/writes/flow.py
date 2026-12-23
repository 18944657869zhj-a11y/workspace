"""写入固定节点：先查真实对象，再弹确认卡，确认后才落库。"""

# 专科 guarded 工具从 invoke_guarded_write 进入，本模块负责准备参数、interrupt、接收决策和调用原始写工具。
# Redis 保存追问草稿与待确认参数，LangGraph checkpoint 保存暂停位置；二者共同支撑跨轮确认，但都不能替代实时对账。
from __future__ import annotations

import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import interrupt

from app.agents.runtime import invoke_tool, last_user_text
from app.agents.write_const import WRITE_LABELS, WRITE_TOOLS
from app.agents.writes.policy import (
    _MEAL_NOT_LOG,
    cached_write_decision,
    fridge_delete_followup,
    is_query_turn,
    write_action,
)
from app.agents.writes.extract import (
    LOCATIONS,
    MEAL_EN,
    PROFILE_LISTS,
    PROFILE_SCALARS,
    clean_add_name,
    fridge_delete_state,
    llm_extract,
    merge_extract,
    named_fridge_items,
    needs_llm,
    parse_day,
    parse_expiry,
    parse_meal_type,
    fill_meal_weights,
    foods_from_meal_text,
    fridge_add_name,
    fridge_delete_ask,
    fridge_quantity,
    infer_fridge_category,
    match_fridge_item,
    match_meal,
    match_plan_item,
    relative_weight_kg,
    resolve_fridge_delete,
    rule_extract,
)
from app.infra.cache import cache_delete, cache_get, cache_set
from app.agents.writes.messages import _ASK, _SUCCESS_OK, _ask, _card, _cards, _tools
from app.agents.writes.prepare import prepare_write
from app.tools.draft import last_plan_draft, remember_plan_draft

logger = logging.getLogger("assistant.write")


class _ItemId(BaseModel):
    # 冰箱更新和删除共用正整数主键约束，页面 seq 或删除件数不能通过该模型冒充 item_id。
    item_id: int = Field(gt=0)


class _MealId(BaseModel):
    # meal_id 定位真实餐次，可选 meal_type 只用于复刻目标餐次。
    meal_id: int = Field(gt=0)
    meal_type: str | None = None


class _AddFridge(BaseModel):
    # 添加卡只需要业务字段，数据库 id 由创建后产生；缺省位置/分类也是可编辑预览值。
    name: str = Field(min_length=1)
    quantity: str = "1"
    location: str = "冷藏"
    category: str = "其他"
    expiry_date: str | None = None


class _LogMeal(BaseModel):
    # foods 在函数内另查空列表，meal_type 缺省午餐与规则抽取默认一致。
    foods: list[dict[str, Any]]
    meal_type: str = "lunch"


def validate_write_args(name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    # 用户编辑确认卡后必须重新校验，不能信任 interrupt 前生成参数仍然完整有效。
    try:
        if name in {"delete_fridge_item", "update_fridge_item"}:
            # int 转换兼容前端数字字符串，Pydantic gt=0 再拒绝空值、零和负数。
            parsed = {**args, "item_id": int(args.get("item_id"))}
            _ItemId.model_validate({"item_id": parsed["item_id"]})
            return parsed
        if name in {"delete_meal", "clone_meal"}:
            parsed = {**args, "meal_id": int(args.get("meal_id"))}
            _MealId.model_validate(parsed)
            return parsed
        if name == "add_fridge_item":
            return _AddFridge.model_validate(args).model_dump()
        if name == "log_meal":
            data = _LogMeal.model_validate(args)
            # 空食物列表不能生成一条“吃了但没吃任何东西”的账本记录。
            if not data.foods:
                return None
            return data.model_dump()
        if name == "save_meal_plan":
            draft = args.get("draft")
            # 兼容前端把草稿序列化为 JSON 字符串的编辑结果。
            if isinstance(draft, str):
                draft = json.loads(draft)
            # days 是方案草稿的基本结构，缺失时不允许保存空方案。
            if not (isinstance(draft, dict) and draft.get("days")):
                return None
            return {"draft": draft}
        if name == "apply_replace_plan_item":
            item_id = int(args.get("item_id"))
            draft = args.get("draft")
            if isinstance(draft, str):
                draft = json.loads(draft)
            if item_id <= 0 or not (isinstance(draft, dict) and draft.get("dish_name")):
                return None
            # 替换参数只保留已保存方案项 id 和预览草稿，避免额外编辑字段透传。
            return {"item_id": item_id, "draft": draft}
        # 其它动作保留参数字典，由对应业务工具继续执行自己的字段校验。
        return dict(args)
    except (TypeError, ValueError, ValidationError, json.JSONDecodeError):
        # None 是统一拒绝信号，run_write 会终止本次写入而不是尝试部分参数。
        return None


def _audit_write(state: dict[str, Any], name: str, args: dict[str, Any], result: Any) -> None:
    # 审计只记录实际提交后的动作与结果；截断长草稿避免完整方案或长文本淹没日志。
    logger.info(
        "write_commit user=%s session=%s tool=%s args=%s result=%s",
        state.get("user_id"),
        state.get("session_id"),
        name,
        json.dumps(args, ensure_ascii=False, default=str)[:500],
        json.dumps(result, ensure_ascii=False, default=str)[:300],
    )

def write_cache_key(user_id: int, session_id: str) -> str:
    # 待确认参数按用户和会话隔离；空 session 的用户级兜底也避免跨用户共享。
    return f"asst_write_pending:{user_id}:{session_id or user_id}"


def write_draft_key(user_id: int, session_id: str) -> str:
    # 追问草稿与待确认卡使用不同键，避免“还没形成卡片”和“已经暂停待决策”混为一谈。
    return f"asst_write_draft:{int(user_id)}:{session_id or user_id}"


def remember_write_draft(user_id: int, session_id: str, draft: dict[str, Any]) -> None:
    # 只有带 action 的草稿才有续接价值；一小时未续答即失效，避免旧追问长期影响新对话。
    if isinstance(draft, dict) and draft.get("action"):
        cache_set(write_draft_key(user_id, session_id), draft, ttl_sec=3600)


def last_write_draft(user_id: int, session_id: str) -> dict[str, Any] | None:
    # 读取时再次校验结构，路由只会把有效草稿用于跟进纠偏。
    data = cache_get(write_draft_key(user_id, session_id))
    return data if isinstance(data, dict) and data.get("action") else None


def clear_write_draft(user_id: int, session_id: str) -> None:
    # 已形成正式确认卡后清掉追问草稿，后续由 checkpoint 和 pending 参数接管。
    cache_delete(write_draft_key(user_id, session_id))


def _recent_user_text(messages: list[Any], limit: int = 4) -> str:
    # 只拼接最近几条真实用户消息，系统事实和工具结果不进入规则抽取文本。
    texts: list[str] = []
    for msg in messages or []:
        if isinstance(msg, HumanMessage):
            content = msg.content
            texts.append(content if isinstance(content, str) else str(content))
    return "\n".join(texts[-limit:])


def _resume_decisions(resume: Any) -> list[dict[str, Any]]:
    # 兼容标准 {decisions:[...]}、单条决策和列表三种续跑输入，统一交给同一提交逻辑。
    if isinstance(resume, dict):
        rows = resume.get("decisions") or []
        # 标准包装中有列表时优先使用，非字典项无法表达审批决策，直接忽略。
        if rows:
            return [row for row in rows if isinstance(row, dict)]
        if resume.get("type"):
            return [resume]
    if isinstance(resume, list):
        return [row for row in resume if isinstance(row, dict)]
    return []


def _success_text(name: str, args: dict[str, Any], result: Any) -> str:
    # 文案依据真实工具结果区分成功与失败，不能只凭“已调用”就声称修改完成。
    data = result if isinstance(result, dict) else {}
    if name == "delete_fridge_item":
        return "已按确认从冰箱移除这件食材。" if data.get("success", True) else "这件食材没有删掉。"
    if name == "add_fridge_item":
        return f"已按确认把{args.get('name') or '食材'}加入冰箱。"
    if name == "update_fridge_item":
        return "已按确认更新这件冰箱食材。" if data.get("success", True) else "这件食材没有更新成功。"
    if name == "log_meal":
        return "已按确认记下这餐。" if data.get("meal_id") else str(data.get("message") or "这餐没有记上。")
    if name == "clone_meal":
        return "已按确认复刻这餐。" if data.get("meal_id") else "这餐没有复刻成功。"
    if name == "delete_meal":
        return "已按确认删除这餐。" if data.get("success", True) else "这餐没有删掉。"
    return _SUCCESS_OK.get(name, "已按确认完成这项修改。")


def _halt(text: str) -> dict[str, Any]:
    # 追问、拒绝、参数无效或执行异常都结束写处理；没有 ToolMessage 表示未形成写结果。
    return {"messages": [AIMessage(content=text)], "write_handled": True}


def _edited_args(decision: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    # 非编辑决策沿用原卡参数；编辑缺少合法 args 时也回退原参数，随后仍会统一校验。
    if decision.get("type") != "edit":
        return args
    edited = (decision.get("edited_action") or {}).get("args")
    return edited if isinstance(edited, dict) else args


def _parse_item_id(raw: Any) -> int:
    # 非法 id 统一归一为 0，实时库存映射中不会有该键，因此会被守卫拒绝。
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


async def _live_fridge(listed: BaseTool | None) -> dict[int, dict[str, Any]]:
    # 确认期间库存可能被其它页面修改，提交前重查并以 id 建索引，不能相信旧确认卡仍有效。
    if listed is None:
        return {}
    return {
        int(row["id"]): row
        for row in (await invoke_tool(listed)).get("items") or []
        if row.get("id") is not None
    }


def _done(name: str, result: Any, answer: str) -> dict[str, Any]:
    # ToolMessage 带结构化提交标记（committed）供完成态守卫判断，AIMessage 提供用户可见说明。
    committed = {"committed": True, "name": name, "result": result}
    return {
        "messages": [
            ToolMessage(
                content=json.dumps(committed, ensure_ascii=False, default=str),
                name=name,
                tool_call_id="write",
            ),
            AIMessage(content=answer),
        ],
        "write_handled": True,
    }


async def _commit_fridge_delete(
    tools: list[BaseTool],
    prepared: dict[str, Any],
    requests: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    # 冰箱删除单独实现是因为支持多动作卡、批量工具和失败补偿；其它写动作走普通单提交路径。
    named = _tools(tools)
    tool = named.get("delete_fridge_item")
    listed = named.get("fridge_list")
    if len(requests) > 1:
        # 多项卡必须逐项收到决策，数量不符时在任何删除发生前整体终止。
        if len(decisions) != len(requests):
            return _halt("确认项不完整，这次没有删除。")
        if tool is None or listed is None:
            return _halt("这项修改暂时无法执行。")
        # 先一次性验证全部目标仍存在，再开始写，降低批量操作做到一半才发现陈旧 id 的概率。
        live = await _live_fridge(listed)
        targets: list[tuple[int, str]] = []
        # requests 与 decisions 按位置对应，编辑只替换当前请求的 item_id。
        for req, decision in zip(requests, decisions):
            args = dict(req.get("args") or {})
            if decision.get("type") == "edit":
                edited = (decision.get("edited_action") or {}).get("args")
                if isinstance(edited, dict) and edited.get("item_id") is not None:
                    args["item_id"] = edited["item_id"]
            item_id = _parse_item_id(args.get("item_id"))
            row = live.get(item_id)
            if row is None:
                # 任一目标失效就整批不写，避免只删除仍存在的子集而偏离用户确认范围。
                return _halt("有食材已经不在冰箱里，这次没有删除。")
            targets.append((item_id, str(row.get("name") or "食材")))
        removed: list[str] = []
        batch = named.get("delete_fridge_items")
        try:
            if batch is not None:
                # 优先让业务层一次处理整批 id，减少逐项写造成的部分完成窗口。
                result = await invoke_tool(batch, {"item_ids": [item_id for item_id, _ in targets]})
                if isinstance(result, dict) and result.get("success") is False:
                    return _halt("这些食材没有删掉。")
                removed = [item_name for _, item_name in targets]
            else:
                # 无批量工具时顺序软删除；removed 同时记录已成功前缀，供失败时补偿。
                for item_id, item_name in targets:
                    result = await invoke_tool(tool, {"item_id": item_id})
                    if isinstance(result, dict) and result.get("success") is False:
                        restore = named.get("restore_fridge_item")
                        if restore is not None:
                            # 只恢复本次已经删除的前缀，不触碰用户此前已删除的其它库存。
                            for done_id, _ in targets[: len(removed)]:
                                await invoke_tool(restore, {"item_id": done_id})
                        return _halt(f"{item_name}没有删掉。")
                    removed.append(item_name)
        except Exception:  # noqa: BLE001
            restore = named.get("restore_fridge_item")
            if restore is not None:
                # 异常路径也按已成功前缀补偿；这是 best-effort 恢复，不等同于数据库分布式事务。
                for done_id, _ in targets[: len(removed)]:
                    try:
                        await invoke_tool(restore, {"item_id": done_id})
                    except Exception:  # noqa: BLE001
                        # 单项恢复失败仍继续尝试其余项，最终向用户报告本次修改未正常完成。
                        pass
            return _halt("这项修改没有写进去，请稍后再试。")
        # 批量审计聚合记录本次实际目标和名称，不在预览或中断阶段提前记“已写入”。
        _audit_write({"user_id": prepared.get("user_id"), "session_id": prepared.get("session_id")}, "delete_fridge_item", {"item_ids": [i for i, _ in targets]}, {"names": removed})
        return _done("delete_fridge_item", {"success": True, "names": removed}, "已按确认从冰箱移除" + "、".join(removed) + "。")
    # 单删除同样从最新编辑参数取 id，并以实时库存验证；run_write 已在此之前处理任何 reject。
    decision = decisions[0] if decisions else {"type": "reject"}
    args = _edited_args(decision, dict(prepared.get("args") or {}))
    # listed 缺失时 _live_fridge 返回空映射，也会安全终止，而不是跳过对账。
    if _parse_item_id(args.get("item_id")) not in await _live_fridge(listed):
        return _halt("这件食材已经不在冰箱里，这次没有删除。")
    if tool is None:
        return _halt("这项修改暂时无法执行。")
    try:
        # _tool_args 只保留删除所需主键，确认卡里的额外字段不会透传到原始工具。
        result = await invoke_tool(tool, _tool_args("delete_fridge_item", args))
    except Exception:  # noqa: BLE001
        return _halt("这项修改没有写进去，请稍后再试。")
    return _done("delete_fridge_item", result, _success_text("delete_fridge_item", args, result))


def _tool_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    # 提交前按动作重建白名单参数，兼顾前端编辑结果和内部草稿，避免无关字段进入业务工具。
    if name == "save_weekly_report":
        # 周报由服务端按当前用户重新统计，确认卡编辑不能注入其它参数。
        return {}
    if name == "delete_fridge_item":
        return {"item_id": int(args["item_id"])}
    if name == "delete_meal":
        return {"meal_id": int(args["meal_id"])}
    if name == "clone_meal":
        out = {"meal_id": int(args["meal_id"])}
        # 可选目标餐次只有非空时才透传，否则业务工具保持原语义。
        if args.get("meal_type"):
            out["meal_type"] = args["meal_type"]
        return out
    if name == "save_meal_plan":
        draft = args.get("draft")
        if isinstance(draft, str):
            draft = json.loads(draft)
        return {"draft": draft}
    if name == "apply_replace_plan_item":
        draft = args.get("draft")
        if isinstance(draft, str):
            draft = json.loads(draft)
        return {"item_id": int(args["item_id"]), "draft": draft}
    # 档案、添加和记餐等保留已验证参数字典。
    return dict(args)


async def run_write(state: dict[str, Any], tools: list[BaseTool]) -> dict[str, Any]:
    # 首次执行负责准备并 interrupt；确认续跑会重进本函数，但此时应复用缓存并进入决策后的提交段。
    user_id = int(state.get("user_id") or 0)
    session_id = str(state.get("session_id") or "")
    intent = str(state.get("intent") or state.get("active_workflow") or "")
    messages = list(state.get("messages") or [])
    current = last_user_text(messages)
    # guarded 写工具可能已把整理好的字段放进 payload，或显式指定动作（如补答句本身没有动词）。
    forced_action = str(state.get("forced_write_action") or "")
    payload = str(state.get("write_payload") or "").strip()
    effective_action = forced_action or write_action(intent, current)
    # 本轮已带食材名时只用本轮，避免上一句「添加食材吗」污染抽取；跟进句缺名字再看近几轮。
    recent = _recent_user_text(messages) or current
    # 有指代且本轮无食材名时才启用近期上下文，防止旧食物名覆盖新指令。
    follow_up = bool(re.search(r"(这个|那个|它|刚才)", current)) and not fridge_add_name(current)
    draft = last_write_draft(user_id, session_id)
    # 记餐“没记上/不知道克重”等续答需要带历史，冰箱则只对未完成删除草稿开放同类续接。
    meal_follow = intent == "meals" and (
        bool(draft) or bool(_MEAL_NOT_LOG.search(current))
    )
    fridge_follow = (
        intent == "fridge_status"
        and isinstance(draft, dict)
        and draft.get("action") == "delete_fridge_item"
        and fridge_delete_followup(current)
    )
    if follow_up or meal_follow or fridge_follow or (
        effective_action == "add_fridge_item" and not fridge_add_name(current)
    ):
        # 只有明确跟进场景使用多行 recent，其余情况让当前原话拥有最高优先级。
        text = recent
    else:
        text = current or recent
    # payload 是模型整理好的完整摘要（如「蛋糕，数量1个，到期日期2026-12-23」），追加为抽取文本。
    # 删除动作不追加：模型常把库存现状写进 payload（如「2个」），会污染按用户原话解析的删除件数。
    if payload and effective_action != "delete_fridge_item":
        text = f"{text}\n{payload}" if text else payload
    key = write_cache_key(user_id, session_id)
    prepared = cache_get(key)
    # 缓存必须对应当前用户原话且是合法写动作，过期或其它中断留下的卡片不能复用。
    if not (isinstance(prepared, dict) and prepared.get("user_text") == current and prepared.get("name") in WRITE_TOOLS):
        prepared = await prepare_write(
            intent=intent,
            text=text,
            tools=tools,
            user_id=user_id,
            cache_text=current,
            draft=draft,
            forced_action=forced_action,
        )
        if prepared.get("ask"):
            saved = prepared.get("draft")
            # 记餐即使还没形成具体草稿也保存动作标记，让下一句“不知道多少克”留在记餐链。
            if not saved and intent == "meals":
                saved = {"action": "log_meal"}
            if saved:
                remember_write_draft(user_id, session_id, saved)
            # 追问尚未 interrupt，更没有调用原始写工具；write_handled 防止专科再生成一套回答。
            return _halt(str(prepared["ask"]))
        # 一旦形成确认卡，追问草稿的使命结束，后续由 checkpoint 恢复本节点。
        clear_write_draft(user_id, session_id)
        prepared = {**prepared, "user_text": current}
        # interrupt 续跑会重进本节点；缓存确认卡参数，避免方案预览被重新生成。
        # 一小时有效期也限制陈旧确认参数的复用时间，最终对象有效性仍会实时重查或由业务层校验。
        cache_set(key, prepared, ttl_sec=3600)
    # 第一次调用在此暂停并向前端发确认卡；Command(resume) 续跑时返回用户决策而不再次准备预览。
    resume = interrupt(prepared["interrupt"])
    # 用户已经作出决策，删除 pending 防止下一次新对话误续用旧卡。
    cache_delete(key)
    decisions = _resume_decisions(resume)
    requests = list((prepared.get("interrupt") or {}).get("action_requests") or [])
    # 任一项拒绝都取消整个动作组，批量删除不会只执行被批准的子集。
    if any(row.get("type") == "reject" for row in decisions):
        return _halt("已取消这项修改。")
    name = str(prepared["name"])
    # 删除有独立的多项决策和补偿逻辑，不能走下面的单参数普通提交。
    if name == "delete_fridge_item":
        return await _commit_fridge_delete(tools, prepared, requests, decisions)
    # 普通动作只对应一个请求；服务层已在续跑前校验决策数量和编辑动作名。
    decision = decisions[0] if decisions else {"type": "reject"}
    args = _edited_args(decision, dict(prepared.get("args") or {}))
    # 用户可能编辑过 id、克重或草稿，因此批准和编辑两条路径都必须经过相同参数校验。
    checked = validate_write_args(name, args)
    if checked is None:
        return _halt("确认卡参数无效，这次没有写入。")
    args = checked
    # 从原始工具表取真实写工具，guarded 版本只负责进入本确认流程，不能用于最终提交。
    tool = _tools(tools).get(name)
    if tool is None:
        return _halt("这项修改暂时无法执行。")
    try:
        # 这是普通写路径唯一实际落库调用点，位于 interrupt、决策和参数校验之后。
        result = await invoke_tool(tool, _tool_args(name, args))
    except Exception:  # noqa: BLE001
        # 工具异常不外抛成模糊成功回答，明确告知未写入。
        return _halt("这项修改没有写进去，请稍后再试。")
    # 只有工具正常返回后才记审计并生成完成消息。
    _audit_write(state, name, args, result)
    return _done(name, result, _success_text(name, args, result))


async def invoke_guarded_write(action: str, state: dict[str, Any], tools: list[BaseTool]) -> str:
    """专科写工具入口：准备确认卡并 interrupt；返回含 committed 的结构化 JSON。"""
    # 合并 InjectedState 与本轮 ContextVar 状态，使 guarded 工具无需自行解析用户或会话。
    merged = dict(state or {})
    if action:
        merged["forced_write_action"] = action
    out = await run_write(merged, tools)
    # interrupt 会在 run_write 内暂停图；正常返回时按结构化提交标记返回 JSON，不拍平成自然语言。
    messages = list(out.get("messages") or [])
    for msg in messages:
        if isinstance(msg, ToolMessage):
            raw = msg.content if isinstance(msg.content, str) else str(msg.content)
            try:
                data = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                data = None
            if isinstance(data, dict) and data.get("committed") is True:
                return json.dumps(
                    {
                        "committed": True,
                        "name": data.get("name") or action,
                        "result": data.get("result"),
                    },
                    ensure_ascii=False,
                    default=str,
                )
    text = ""
    for msg in reversed(messages):
        content = getattr(msg, "content", "")
        if content:
            text = content if isinstance(content, str) else str(content)
            break
    return json.dumps(
        {"committed": False, "name": action, "message": text or "这项修改还没有完成。"},
        ensure_ascii=False,
        default=str,
    )

