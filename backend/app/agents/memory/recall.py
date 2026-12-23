"""会话摘要与长期记忆反思：失败只打日志，不阻断主回答。

Hermes 架构对齐：
- 反思默认走主模型（可配置切回本地 qwen1.5b）；
- 反思输出变成对当前有界记忆的操作（add / replace / remove），而不是覆盖式整条重写；
- 触发用「信号词优先 + 每 N 个用户轮兜底」闸门，寒暄/拒答/固定响应/空回答跳过；
- 输入只带用户原话与截断后的助手回答，避免整张长表格拖慢 prefill。
"""

# AssistantService 在回答完成后的后台任务调用本模块；摘要写回会话行，长期记忆交给 repository 落库。
# 本模块只生成操作指令与过滤候选，不在线阻塞主回答，也不直接修改健康档案或业务数据。
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from app.agents.memory.memory import (
    allow_memory_write,
    filter_messages_for_summary,
    memory_conflicts_profile,
    memory_usage_breakdown,
    memories_text,
    target_for_kind,
    validate_memory_candidate,
)
from app.core.config import get_settings
from app.core.logging import get_logger
from app.llm.json import invoke_structured

logger = get_logger("assistant.recall")

# 记忆信号词：出现这些表达才主动反思偏好/忌口/习惯/目标等长期信息。
_MEMORY_SIGNAL = re.compile(
    r"(喜欢|爱吃|爱喝|不喜欢|讨厌|不吃|不能吃|忌口|过敏|以后|每天|每次|总是|习惯|"
    r"目标|减肥|减脂|增肌|增重|体重|长期|记住|记一下|记下|偏好|口味|素食|清淡|少油|少盐|少糖|"
    r"规律|我平时|一般我|一直以来|戒酒|戒烟)"
)
# 寒暄/确认/取消这类轮次没有记忆增量，直接跳过反思。
_SKIP_TURN = re.compile(
    r"^(你好|您好|嗨|哈喽|hello|hi|在吗|谢谢.*|多谢.*|感谢.*|再见|拜拜|"
    r"确定|确认|好的|是的|可以|行|嗯|ok|OK|嗯嗯|取消|算了|不用了|不要了)[。.!！?？]*$"
)
# 寒暄、医疗拒答、配料表固定响应意图不做记忆反思。
_SKIP_INTENTS = frozenset({"refuse_handoff", "refuse_or_handoff", "label", "chitchat"})


def _memory_feature() -> str:
    """长期记忆反思模型选择：main=主模型 DeepSeek；fast=本地 qwen1.5b。"""
    settings = get_settings()
    mode = str(getattr(settings, "memory_reflect_model", "main") or "main").strip().lower()
    return "assistant" if mode == "fast" else "chat"


class SummaryOut(BaseModel):
    # 结构化输出限制模型只返回摘要字段，避免额外解释污染会话历史。
    summary: str = Field(default="", description="压缩后的会话摘要，只保留约束、决定和未完成问题")


class MemoryOpOut(BaseModel):
    """有界记忆整理操作（Hermes add/replace/remove）。"""

    action: str = Field(default="", description="add / replace / remove")
    target: str = Field(default="", description="user（用户偏好/忌口）或 memory（Agent 笔记）；add 可留空按 kind 推断")
    kind: str = Field(default="", description="taste / avoid / habit / other")
    content: str = Field(default="", description="add/replace 的新内容；remove 留空")
    old_text: str = Field(default="", description="replace/remove 要匹配的旧条目唯一子串")


class ReflectOpsOut(BaseModel):
    ops: list[MemoryOpOut] = Field(default_factory=list)


def summarize_session(previous_summary: str, older_messages: list[dict[str, Any]]) -> str:
    # 只压缩窗口之外的旧消息；最近窗口仍保留原文，避免摘要丢失短期指代细节。
    kept = filter_messages_for_summary(older_messages)
    if not kept and not previous_summary:
        # 没有旧摘要也没有有效内容时不发起空模型调用。
        return previous_summary
    # 没有新增有效消息时仍给模型明确占位，使旧摘要可压缩延续而不是因空 transcript 报错。
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in kept) or "（无新增可摘要内容）"
    try:
        data = invoke_structured(
            SummaryOut,
            "你在压缩一段健康助手会话。只保留用户约束、偏好、纠正、已接受或否定的建议、未完成问题、后续指代对象。"
            "不要写入寒暄、指南条文复述、冰箱瞬时状态、医疗结论。后出现的说法覆盖先前说法。输出 summary。",
            f"已有摘要：{previous_summary or '无'}\n待压缩对话：\n{transcript}",
            feature=_memory_feature(),
            run_name="memory.summarize",
        )
        text = str(data.summary or "").strip()
        # 空输出视为失败并保留旧摘要，防止一次异常模型响应抹掉已有上下文。
        return text or previous_summary
    except Exception as exc:  # noqa: BLE001
        # 回合后任务与主事务解耦，摘要失败只损失压缩更新，不回滚已返回的回答。
        logger.warning("会话摘要失败：%s", exc)
        return previous_summary


def should_reflect(
    *,
    message: str,
    answer: str,
    intent: str,
    messages: list[dict[str, Any]],
) -> bool:
    """背景反思闸门：开关 + 跳过规则 + 信号词优先 + 每 N 个用户轮兜底。"""
    settings = get_settings()
    if not bool(getattr(settings, "memory_reflect_enabled", True)):
        return False
    text = str(message or "").strip()
    if not text or not str(answer or "").strip():
        return False
    if intent in _SKIP_INTENTS:
        return False
    if _SKIP_TURN.match(text):
        return False
    if _MEMORY_SIGNAL.search(text):
        return True
    interval = int(getattr(settings, "memory_reflect_interval", 4) or 0)
    if interval <= 0:
        return False
    user_turns = sum(1 for item in messages or [] if str(item.get("role") or "") == "user")
    return user_turns > 0 and user_turns % interval == 0


def _reflect_prompt(current_text: str, user_text: str, assistant_text: str) -> str:
    max_chars = int(getattr(get_settings(), "memory_reflect_max_answer_chars", 400) or 400)
    short_answer = str(assistant_text or "").strip()[:max_chars]
    return f"""当前长期记忆与容量：
{current_text or "（暂无长期记忆）"}

请判断这轮对话是否包含应写入/调整长期记忆的稳定偏好、忌口、习惯、目标或纠正信息。
规则：
1. 一次性问答、冰箱库存、今日饮食、医疗诊断用药、寒暄都不要记；
2. 已有相同条目不要重复 add；需要修改/合并旧条目用 replace（old_text 用旧条目里的唯一子串），淘汰过时条目用 remove；
3. target=user 放用户偏好/忌口/口味（常用 kind=taste/avoid）；target=memory 放 Agent 笔记/习惯/其他（kind=habit/other）；
4. kind 只能是 taste / avoid / habit / other；单条内容精炼（不超过 120 字）；
5. 如果某个通道使用率接近或已满（>=80%），优先 replace 合并或 remove 淘汰，再考虑 add；
6. 没有值得记的就返回空 ops。

用户：{user_text}
助手：{short_answer}"""


def reflect_memories(
    *,
    user_text: str,
    assistant_text: str,
    profile: dict[str, Any] | None,
    memories: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """生成并过滤记忆操作列表（add/replace/remove）；失败返回空列表。"""
    rows = list(memories or [])
    current_text = memories_text(rows) if rows else ""
    usage = memory_usage_breakdown(rows)
    try:
        data = invoke_structured(
            ReflectOpsOut,
            (
                "你是膳识家健康助手的长期记忆整理器，只输出 JSON。"
                "按当前记忆与容量，输出对记忆条目的操作列表 ops（add / replace / remove）；"
                "没有值得记的就返回空数组。不要输出多余解释。"
            ),
            _reflect_prompt(current_text, user_text, assistant_text),
            feature=_memory_feature(),
            run_name="memory.reflect",
        )
    except Exception as exc:  # noqa: BLE001
        # 反思是可选增强，模型或结构校验失败时本轮直接不产记忆。
        logger.warning("记忆反思失败：%s", exc)
        return []
    if not data.ops:
        return []
    ops: list[dict[str, Any]] = []
    for raw in data.ops:
        action = str(raw.action or "").strip().lower()
        target = str(raw.target or "").strip().lower()
        if target and target not in {"user", "memory"}:
            continue
        old_text = str(raw.old_text or "").strip()
        if action == "remove":
            if old_text:
                ops.append({"action": "remove", "target": target, "old_text": old_text})
            continue
        content = str(raw.content or "").strip()
        if action == "add":
            kind = str(raw.kind or "").strip().lower()
            norm_target, norm_kind, text, err = validate_memory_candidate(
                kind, content, profile=profile, target=target
            )
            if err is None:
                ops.append(
                    {"action": "add", "target": norm_target, "kind": norm_kind, "content": text}
                )
            continue
        if action == "replace":
            if not old_text or not content:
                continue
            kind = str(raw.kind or "").strip().lower()
            if not kind:
                # replace 未带 kind 时沿旧条目类别；这里先按 other 做安全/冲突校验，repo 再沿用旧 kind。
                kind = "other"
            norm_target, norm_kind, text, err = validate_memory_candidate(
                kind, content, profile=profile, target=target
            )
            if err is None:
                # 保留空 kind 让 repo 沿用旧条目的 kind（若模型没显式改类别）
                out_kind = norm_kind if str(raw.kind or "").strip() else ""
                ops.append(
                    {
                        "action": "replace",
                        "target": norm_target if target else "",
                        "kind": out_kind,
                        "content": text,
                        "old_text": old_text,
                    }
                )
    # 保留 usage 计算调用，便于未来按通道限流（当前仅服务 prompt 注入）
    _ = usage
    return ops
