"""结果提取与完成态守卫：last_ai_text / sources / result_payload / claimed_write_without_commit。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from app.agents.observability.ledger import ledger_for_result
from app.core.config import get_settings
from app.agents.safety.verifier import ground_answer
from app.agents.writes.contract import WRITE_TOOLS

logger = logging.getLogger("assistant.turn")

# 完成态措辞：只有真的调用了写工具才允许出现，否则是模型自报成功。
_COMPLETION_CLAIM = re.compile(
    r"(已(?:经)?(?:为您|为你|帮您|帮你)?(?:提交|添加|加|记录|记|保存|删除|删|改|修改|更新|复刻|移除|录入|设置|设为)|"
    r"已从.{0,24}(?:更新|修改|改为|变成|变为)|"
    r"完成(?:录入|添加|记录|保存|修改|更新)|录入成功|写入成功|已按确认)"
)


def last_ai_text(messages: list[Any]) -> str:
    """取最后一条不含 tool_calls 的助手正文，作为本轮最终回答。"""
    # 工具调用轮的 AIMessage 可能正文为空或只是中间计划，最终回答应取最后一个纯文本 AI 消息。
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


def sources_from_tools(messages: list[Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """从工具结果里抽出引用 sources，以及 refused/cached/count 等观测字段。"""
    sources: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    for msg in messages:
        # 只有 ToolMessage 携带可核验工具返回，模型自述的 sources 不作为引用来源。
        if not isinstance(msg, ToolMessage):
            continue
        raw = msg.content if isinstance(msg.content, str) else str(msg.content)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # 非 JSON 工具文本可以参与回答，但无法提取结构化引用，直接跳过。
            continue
        if not isinstance(data, dict):
            continue
        if data.get("sources"):
            # 后出现的检索结果成为最终引用集，与最后一次有效补查保持一致。
            sources = list(data["sources"])
        # 观测元数据逐工具合并，只暴露约定键，避免完整工具响应进入接口 meta。
        meta = {
            **meta,
            **{k: data[k] for k in ("refused", "cached", "count") if k in data},
        }
    return sources, meta


def _tool_message_committed(msg: Any) -> bool:
    """ToolMessage 是否为结构化已提交（committed: true）；不读账本、不看模型自述。"""
    raw = getattr(msg, "content", "")
    text = raw if isinstance(raw, str) else str(raw)
    try:
        data = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and data.get("committed") is True


def claimed_write_without_commit(answer: str, messages: list[Any]) -> bool:
    """回答声称已改但本轮没有结构化提交证据时返回 True，防止模型自报成功。"""
    # 只有带 committed=true 的 ToolMessage 才是提交证据；取消/追问产生的同名 ToolMessage 不算。
    if not _COMPLETION_CLAIM.search(answer or ""):
        return False
    for msg in messages:
        if (
            isinstance(msg, ToolMessage)
            and str(getattr(msg, "name", "") or "") in WRITE_TOOLS
            and _tool_message_committed(msg)
        ):
            return False
    return True


def _write_commit_info(messages: list[Any]) -> dict[str, Any] | None:
    """从最后一个写工具 ToolMessage 提取提交观测信息（仅观测，不参与守卫判断）。"""
    for msg in reversed(messages or []):
        if not isinstance(msg, ToolMessage):
            continue
        name = str(getattr(msg, "name", "") or "")
        if name not in WRITE_TOOLS:
            continue
        raw = msg.content if isinstance(msg.content, str) else str(msg.content)
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and "committed" in data:
            return {
                "name": data.get("name") or name,
                "committed": bool(data.get("committed")),
                "result": data.get("result") if data.get("committed") else data.get("message"),
            }
    return None


def result_payload(
    result: dict[str, Any],
    previous_workflow: str,
    *,
    prelude_leaked: bool = False,
) -> dict[str, Any]:
    """把图最终状态收成接口返回：回答、意图、引用、观测字段。"""
    messages = result.get("messages") or []
    # 最终正文与流式 delta 使用同一消息选择规则，避免工具调用中间态成为账本回答。
    answer = last_ai_text(messages) or ""
    active = str(result.get("active_workflow") or result.get("intent") or "")
    sources, meta = sources_from_tools(messages)
    claimed = claimed_write_without_commit(answer, messages)
    # 完成态守卫：模型可能自报「已记录」，但本轮没有结构化提交证据就一律不认。
    if claimed:
        answer = "我还没有执行这项修改。请确认要添加、修改或删除什么，我会先给你确认卡。"
    grounded = ground_answer(answer, messages) if get_settings().assistant_ground_answer else answer
    commit = _write_commit_info(messages)
    # 决策账本随 meta 返回；观测构造失败时不影响回答与既有字段（观测不参与决策/守卫）。
    try:
        decision = ledger_for_result(
            result,
            claimed_without_commit=claimed,
            prelude_leaked=prelude_leaked,
            commit=commit,
        )
    except Exception:  # noqa: BLE001
        decision = {}
    if decision:
        meta = {**meta, "decision": decision}
    # 结构化日志（账本写入点 2）+ 轻量指标；任何失败都吞掉。
    try:
        from app.agents.observability import metrics

        if claimed:
            metrics.record("guard.claimed_without_commit")
        if prelude_leaked:
            metrics.record("guard.prelude_leaked")
        summary = {
            "trace_id": (decision or {}).get("trace_id", ""),
            "user_id": result.get("user_id"),
            "session_id": result.get("session_id"),
            "intent": (decision or {}).get("intent", {}).get("value", ""),
            "source": (decision or {}).get("intent", {}).get("source", ""),
            "degraded": (decision or {}).get("degraded", {}).get("flag", False),
            "agent": (decision or {}).get("agent", {}),
            "guard": (decision or {}).get("guard", {}),
            "answer_len": len(grounded or ""),
        }
        logger.info("assistant_turn %s", json.dumps(summary, ensure_ascii=False, default=str))
    except Exception:  # noqa: BLE001
        pass
    return {
        # ground_answer 只做风险提示，不替换业务工具的真实数据或重新计算营养。
        "answer": grounded,
        "intent": result.get("intent") or active or "guide",
        "active_workflow": active,
        "previous_workflow": previous_workflow,
        "sources": sources,
        "meta": meta,
        "messages": messages,
    }
