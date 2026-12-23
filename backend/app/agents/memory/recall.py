"""会话摘要与长期记忆反思：失败只打日志，不阻断主回答。"""

# AssistantService 在回答完成后的后台任务调用本模块；摘要写回会话行，长期记忆交给 repository 去重落库。
# 本模块只生成和过滤候选内容，不在线阻塞主回答，也不直接修改健康档案或业务数据。
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.agents.memory.memory import allow_memory_write, filter_messages_for_summary, memory_conflicts_profile
from app.core.logging import get_logger
from app.llm.json import invoke_structured

logger = get_logger("assistant.recall")


class SummaryOut(BaseModel):
    # 结构化输出限制模型只返回摘要字段，避免额外解释污染会话历史。
    summary: str = Field(default="", description="压缩后的会话摘要，只保留约束、决定和未完成问题")


class MemoryItem(BaseModel):
    # kind 供长期记忆查询分类，content 是后续可注入系统上下文的一条稳定事实。
    kind: str = Field(description="taste / avoid / habit / other")
    content: str = Field(description="稳定事实短句")


class ReflectOut(BaseModel):
    # write 是模型的候选建议，真正写入前还要经过类型、稳定性和档案冲突三层程序过滤。
    write: bool = Field(default=False, description="是否值得写入长期记忆")
    items: list[MemoryItem] = Field(default_factory=list)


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
            feature="assistant",
            run_name="memory.summarize",
        )
        text = str(data.summary or "").strip()
        # 空输出视为失败并保留旧摘要，防止一次异常模型响应抹掉已有上下文。
        return text or previous_summary
    except Exception as exc:  # noqa: BLE001
        # 回合后任务与主事务解耦，摘要失败只损失压缩更新，不回滚已返回的回答。
        logger.warning("会话摘要失败：%s", exc)
        return previous_summary


def reflect_memories(
    *,
    user_text: str,
    assistant_text: str,
    profile: dict[str, Any] | None,
) -> list[dict[str, str]]:
    # 输入是刚完成的一轮问答和当前档案；输出只是候选记忆，调用方负责持久化。
    try:
        data = invoke_structured(
            ReflectOut,
            "判断这轮对话是否包含跨会话仍成立的稳定偏好或事实。"
            "一次性问答、冰箱库存、今日饮食、医疗诊断用药都不要记。"
            "kind 只能是 taste/avoid/habit/other。没有值得记的就 write=false。",
            f"用户：{user_text}\n助手：{assistant_text}",
            feature="assistant",
            run_name="memory.reflect",
        )
    except Exception as exc:  # noqa: BLE001
        # 反思是可选增强，模型或结构校验失败时本轮直接不产记忆。
        logger.warning("记忆反思失败：%s", exc)
        return []
    if not data.write:
        # 模型判断没有跨会话价值时，即使 items 非空也不采信。
        return []
    out: list[dict[str, str]] = []
    for item in data.items or []:
        kind = str(item.kind or "").strip()
        content = str(item.content or "").strip()
        # 白名单阻止模型自造分类，保证后续查询和展示只处理约定类型。
        if kind not in {"taste", "avoid", "habit", "other"}:
            continue
        # 医疗、瞬时库存、寒暄等即使被模型标为稳定事实也不能进入长期记忆。
        if not allow_memory_write(kind, content):
            continue
        # 档案是过敏与忌口的权威来源，候选记忆不得与其形成“喜欢吃过敏原”之类矛盾。
        if memory_conflicts_profile(content, profile):
            continue
        # 限制单条长度，避免模型把整段回答作为一条记忆写入并长期膨胀上下文。
        out.append({"kind": kind, "content": content[:255]})
    return out
