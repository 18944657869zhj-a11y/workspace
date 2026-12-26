"""助手会话记忆：Redis 只缓存最近窗口；全量原文以 MySQL 账本为准。

隔离键：assistant:session:{user_id}:{session_id} —— 必须同时含用户与会话，禁止只用 session_id。
"""

# AssistantService 在跑图前读取账本和热缓存、调用本模块打包上下文，完成后写回热缓存并异步更新摘要/长期记忆。
# 本模块区分三种生命周期：MySQL 全量账本、Redis 最近窗口、LangGraph checkpoint；三者不能用同一个键或相互替代。
from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.core.config import get_settings
from app.infra.cache import cache_delete, cache_get, cache_set

# 进模型的最近窗口：约 12 轮；Redis TTL 只影响热缓存，不影响账本
# 热缓存一天未续期即可失效，之后仍可从 MySQL 账本恢复，不会因缓存过期丢失会话原文。
_TTL_SEC = 60 * 60 * 24
# 窗口按消息条数而不是字符数截断，24 条通常对应 12 个 user/assistant 回合。
_MAX_MESSAGES = 24  # user/assistant 交替，约 12 轮
# 长期记忆最多注入 50 条（实际由字符上限约束，防止异常数据无限增长）
_MAX_MEMORIES = 50
# Hermes 式双通道：user=用户偏好/忌口（USER PROFILE）；memory=Agent 笔记/习惯（MEMORY）
MEMORY_TARGETS = ("user", "memory")
MEMORY_KINDS = ("taste", "avoid", "habit", "other")
_TARGET_OF_KIND = {"taste": "user", "avoid": "user", "habit": "memory", "other": "memory"}


def target_for_kind(kind: str) -> str:
    """kind 缺省目标通道：taste/avoid 归用户通道，habit/other 归 Agent 笔记通道。"""
    return _TARGET_OF_KIND.get(str(kind or "").strip(), "memory")


def memory_char_limit(target: str) -> int:
    """按目标通道取字符上限（配置化，默认对齐 Hermes 1375 / 2200）。"""
    settings = get_settings()
    if target == "user":
        return int(getattr(settings, "memory_user_char_limit", 1375) or 1375)
    return int(getattr(settings, "memory_agent_char_limit", 2200) or 2200)


def memory_usage_breakdown(rows: list[Any]) -> dict[str, dict[str, Any]]:
    """计算两个通道的条目数/字符数/上限/使用率；rows 可为 ORM 行或字典。"""
    usage: dict[str, dict[str, Any]] = {}
    for target in MEMORY_TARGETS:
        limit = memory_char_limit(target)
        selected = [row for row in rows if _row_target(row) == target]
        used = sum(len(_row_content(row)) for row in selected)
        usage[target] = {
            "entries": len(selected),
            "chars": used,
            "limit": limit,
            "percent": min(100, int(round(used * 100 / limit))) if limit else 0,
        }
    return usage

# 寒暄不进摘要，避免把「你好」压进长期上下文
_DROP_SUMMARY = re.compile(
    r"^(你好|您好|嗨|哈喽|hello|hi|在吗|谢谢.*|多谢.*|感谢.*|再见|拜拜)[。.!！]*$",
    re.I,
)
# 冰箱库存、今日热量会过期，助手回复里这类内容不进摘要
# 只过滤易变事实，不过滤用户的稳定口味、纠正和未完成事项。
_VOLATILE = re.compile(r"(冰箱|临期|过期|库存|今日热量|今天吃了)")
# 医疗内容既不生成长期偏好，也不让摘要成为间接诊断记录。
_MEDICAL = re.compile(r"(确诊|诊断|处方|开药|用药|癌症|肿瘤|化疗|手术)")
# 与医疗正则配套识别固定拒答，防止拒答文本被当成用户已接受的医学结论。
_REFUSE = "没法替代医生"


def session_key(user_id: int, session_id: str) -> str:
    """会话热缓存键，必须同时带 user_id 和 session_id。"""
    sid = (session_id or "").strip()
    # 空会话 id 若拼进键会让不同空会话共用一个入口，因此在缓存边界直接拒绝。
    if not sid:
        raise ValueError("session_id 不能为空")
    # int 规范化用户部分，避免 1 与 01 形成两个逻辑相同的键；session 原样保留以对应账本 UUID。
    return f"assistant:session:{int(user_id)}:{sid}"


def checkpoint_thread_id(user_id: int, session_id: str) -> str:
    """LangGraph checkpoint 线程 id：用户和会话拼在一起，避免串会话。"""
    # 此键专供 saver 恢复图执行位置，与 Redis 热缓存键分开命名，避免两套存储语义混用。
    return f"{int(user_id)}:{(session_id or '').strip()}"


def window_messages(messages: list[dict[str, Any]], limit: int = _MAX_MESSAGES) -> list[dict[str, Any]]:
    """只保留最近窗口内的 user/assistant 消息，丢掉空内容和其它角色。"""
    # 工具、系统和内部事件不进入账本窗口，防止模型把实现细节当用户原话。
    cleaned = [
        m
        for m in messages
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and m.get("content") is not None
    ]
    # 尾部切片保留时间顺序和最新上下文；旧消息由会话摘要承接，而不是简单遗忘。
    return cleaned[-limit:]


def load_session(user_id: int, session_id: str) -> dict[str, Any]:
    """读 Redis 热缓存；没有或结构不对时返回空窗口。"""
    raw = cache_get(session_key(user_id, session_id))
    # Redis 未命中、反序列化出其它类型或旧格式损坏都按冷启动处理，由上层回退 MySQL 账本。
    if not isinstance(raw, dict):
        return {"messages": [], "active_workflow": "", "previous_workflow": ""}
    messages = raw.get("messages") or []
    # messages 类型错误时只丢弃窗口，工作流字段仍可安全恢复。
    if not isinstance(messages, list):
        messages = []
    return {
        # 读取时再次截窗，兼容旧缓存中可能存在的超长列表。
        "messages": window_messages(messages),
        "active_workflow": str(raw.get("active_workflow") or ""),
        "previous_workflow": str(raw.get("previous_workflow") or ""),
    }


def save_session(
    user_id: int,
    session_id: str,
    *,
    messages: list[dict[str, Any]],
    active_workflow: str = "",
    previous_workflow: str = "",
    ttl_sec: int = _TTL_SEC,
) -> None:
    """把最近窗口和工作流写回 Redis；全量原文仍以 MySQL 为准。"""
    # 副作用仅限 Redis；调用方已在账本保存完整问答，这里覆盖热缓存不会裁掉数据库历史。
    cache_set(
        session_key(user_id, session_id),
        {
            "messages": window_messages(messages),
            "active_workflow": active_workflow or "",
            "previous_workflow": previous_workflow or "",
        },
        ttl_sec=ttl_sec,
    )


def clear_session(user_id: int, session_id: str) -> None:
    """删除会话时清掉热缓存。"""
    # 只清热缓存；会话软删除和 checkpoint thread 清理由 AssistantService 分别处理。
    cache_delete(session_key(user_id, session_id))


def append_turn(
    history: list[dict[str, Any]],
    *,
    user_text: str,
    assistant_text: str,
) -> list[dict[str, Any]]:
    """在历史末尾追加本轮用户话和助手回答，不改原列表。"""
    # 保持不可变更新风格，调用方仍需用 window_messages/save_session 决定截窗与持久化。
    out = list(history)
    out.append({"role": "user", "content": user_text})
    out.append({"role": "assistant", "content": assistant_text})
    return out


def is_chitchat(text: str) -> bool:
    """整句只是寒暄/致谢/道别时返回 True。"""
    # 先去标点再整句匹配，使“你好！”可命中，而“你好，帮我记午餐”不会被误判成闲聊。
    cleaned = re.sub(r"[\s，。！？、,.!?~～]", "", (text or "").strip())
    return bool(cleaned) and bool(_DROP_SUMMARY.match(cleaned))


def drop_from_summary(role: str, content: str) -> bool:
    """摘要前过滤：空句、寒暄、医疗拒答、瞬时库存/热量都不进摘要。"""
    text = (content or "").strip()
    # 空内容没有摘要价值，也可避免模型从空行猜测缺失信息。
    if not text:
        return True
    if is_chitchat(text):
        return True
    # 医疗词和固定拒答对双方角色都过滤，防止摘要延续诊疗语义。
    if _REFUSE in text or _MEDICAL.search(text):
        return True
    # 瞬时状态只过滤助手播报；用户原始表达仍可用于识别稳定诉求和后续指代。
    if role == "assistant" and _VOLATILE.search(text):
        return True
    return False


def filter_messages_for_summary(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """筛出适合压缩进会话摘要的消息。"""
    kept: list[dict[str, Any]] = []
    for item in messages:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")
        if drop_from_summary(role, content):
            continue
        # 重建为统一 role/content 结构，去掉账本 id 等与摘要无关的字段。
        kept.append({"role": role, "content": content})
    return kept


def needs_summary(message_count: int, window: int = _MAX_MESSAGES) -> bool:
    """账本消息数超过窗口时，需要把更早内容压成摘要。"""
    # 等于窗口时所有原文仍可见；严格超过后才存在需要压缩的旧消息。
    return message_count > window


def avoid_food_from_memory(content: str, kind: str = "") -> str:
    """从忌口记忆里抽出食材名；过敏条目不走这条，避免和档案过敏原混用。"""
    text = re.sub(r"\s+", "", str(content or ""))
    if not text or "过敏" in text:
        return ""
    raw_kind = str(kind or "").strip().lower()
    if raw_kind not in {"", "avoid"} and not re.search(r"(不吃|忌口|不要放|不要加|不要吃)", text):
        return ""
    text = re.sub(r"^(不吃|忌口|不要放|不要加|不要吃)", "", text)
    return text.strip("的了：:，,。")


def merged_avoid_foods(profile: dict[str, Any] | None, rows: list[Any] | None) -> list[str]:
    """档案忌口加上已生效的普通忌口记忆，供本轮安全过滤立即使用。"""
    out: list[str] = []
    for item in list((profile or {}).get("avoid_foods") or []):
        name = str(item).strip()
        if name and name not in out:
            out.append(name)
    for row in rows or []:
        kind = _row_kind(row)
        content = _row_content(row)
        if kind != "avoid" and "忌口" not in content and "不吃" not in content:
            continue
        name = avoid_food_from_memory(content, kind)
        if name and name not in out:
            out.append(name)
    return out


def profile_safety_text(profile: dict[str, Any] | None) -> str:
    """把过敏原、忌口、目标写成必须遵守的系统约束。"""
    # 没有档案时不注入虚构的“无过敏”，避免把缺数据误解为已确认安全。
    if not profile:
        return ""
    # 已存在档案但列表为空时才显示“无”，目标缺省与业务默认值 balanced 对齐。
    allergens = "、".join(profile.get("allergens") or []) or "无"
    avoid = "、".join(profile.get("avoid_foods") or []) or "无"
    goal = str(profile.get("goal") or "balanced")
    return f"用户健康档案（必须遵守）：目标={goal}；过敏原={allergens}；忌口={avoid}。"


def profile_preference_text(profile: dict[str, Any] | None) -> str:
    """口味偏好可空；没有偏好时不往上下文里塞空句。"""
    # 偏好与安全约束分开，上层可在纯指南问答中省略偏好以减少无关上下文。
    prefs = "、".join((profile or {}).get("preferences") or [])
    return f"口味偏好：{prefs}。" if prefs else ""


def _row_target(row: Any) -> str:
    if isinstance(row, dict):
        target = str(row.get("target") or "").strip()
        return target if target in MEMORY_TARGETS else target_for_kind(str(row.get("kind") or ""))
    target = str(getattr(row, "target", "") or "").strip()
    return target if target in MEMORY_TARGETS else target_for_kind(str(getattr(row, "kind", "") or ""))


def _row_content(row: Any) -> str:
    return str(row.get("content") or "") if isinstance(row, dict) else str(getattr(row, "content", "") or "")


def _row_kind(row: Any) -> str:
    return str(row.get("kind") or "") if isinstance(row, dict) else str(getattr(row, "kind", "") or "")


def memories_text(rows: list[Any], limit: int = _MAX_MEMORIES) -> str:
    """把长期记忆渲染成 Hermes 风格有界文本（带通道头与使用率）；无有效条目返回空串。"""
    valid = [row for row in rows[:limit] if _row_content(row).strip()]
    if not valid:
        return ""
    usage = memory_usage_breakdown(valid)
    sections: list[str] = []
    for target in MEMORY_TARGETS:
        selected = [row for row in valid if _row_target(row) == target]
        if not selected:
            continue
        label = "USER PROFILE" if target == "user" else "MEMORY"
        meta = usage[target]
        header = f"[{label} {meta['percent']}% — {meta['chars']}/{meta['limit']} chars]"
        lines = []
        for row in selected:
            kind = _row_kind(row).strip() or "other"
            lines.append(f"- [{kind}] {_row_content(row).strip()}")
        sections.append(header + "\n" + "\n§\n".join(lines))
    if not sections:
        return ""
    return "用户长期记忆（只能依据以下内容，不要编造）：\n" + "\n".join(sections)


_DIET_WORKFLOWS = frozenset({"kitchen", "meals", "meal_plan", "nutrition", "fridge_status", "shiyun"})
_ASK_ALL_MEMORY = re.compile(r"(记忆|偏好|习惯|忌口|你记得|记住了什么)")
_DIET_CUE = re.compile(r"(吃|菜|餐|口味|推荐|做什么|晚饭|午饭|早饭)")


def select_memories_for_turn(rows: list[Any], user_text: str = "", workflow: str = "") -> list[Any]:
    """按本轮任务挑选要注入的已生效记忆；忌口和过敏始终保留。"""
    text = str(user_text or "")
    intent = str(workflow or "")
    if intent == "profile" or _ASK_ALL_MEMORY.search(text):
        return list(rows)
    selected: list[Any] = []
    diet = intent in _DIET_WORKFLOWS or (not intent and bool(_DIET_CUE.search(text)))
    for row in rows:
        kind = _row_kind(row).strip() or "other"
        content = _row_content(row)
        if kind == "avoid" or "过敏" in content:
            selected.append(row)
            continue
        if diet and kind in {"taste", "habit"}:
            selected.append(row)
            continue
        if intent in {"", "chitchat"} and kind == "taste":
            selected.append(row)
    return selected


def memory_notice_key(user_id: int, session_id: str) -> str:
    return f"asst_memory_notice:{int(user_id)}:{session_id or user_id}"


def push_memory_notice(user_id: int, session_id: str, notice: dict[str, Any]) -> None:
    if not session_id or not notice:
        return
    key = memory_notice_key(user_id, session_id)
    rows = cache_get(key)
    items = list(rows) if isinstance(rows, list) else []
    items.append(notice)
    cache_set(key, items, ttl_sec=3600)


def pop_memory_notices(user_id: int, session_id: str) -> list[dict[str, Any]]:
    key = memory_notice_key(user_id, session_id)
    rows = cache_get(key)
    cache_delete(key)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def memory_snapshot_key(user_id: int, session_id: str) -> str:
    """会话级记忆冻结快照缓存键：与用户+会话隔离。"""
    return f"asst_memory_snapshot:{int(user_id)}:{session_id or user_id}"


def load_memory_snapshot(user_id: int, session_id: str) -> str | None:
    data = cache_get(memory_snapshot_key(user_id, session_id))
    return data if isinstance(data, str) else None


def save_memory_snapshot(user_id: int, session_id: str, text: str) -> None:
    cache_set(memory_snapshot_key(user_id, session_id), text, ttl_sec=_TTL_SEC)


def clear_memory_snapshot(user_id: int, session_id: str) -> None:
    cache_delete(memory_snapshot_key(user_id, session_id))


def today_text(today: date | None = None) -> str:
    """注入当天日期，避免模型用训练记忆里的年月日。"""
    # 默认取应用服务器当前日期；测试可显式传 date 固定相对日期语义。
    day = today or date.today()
    return (
        f"今天是 {day.isoformat()}。"
        "用户说今天、明天、后天等相对日期时，必须按这个日期换算成 YYYY-MM-DD，"
        "禁止使用训练记忆或自行编造的年月日。"
    )


def pack_model_messages(
    *,
    window: list[dict[str, Any]],
    user_text: str,
    safety_text: str = "",
    summary: str = "",
    preference_text: str = "",
    memory_text: str = "",
) -> list[dict[str, str]]:
    """组装进模型的可见上下文：当天日期和安全项始终在，摘要/偏好按需附加。"""
    packed: list[dict[str, str]] = []
    # 日期与安全项不受可选开关影响；摘要、偏好和记忆只有非空时才成为系统块。
    blocks = [
        today_text(),
        *[part for part in (safety_text, summary and f"本会话更早摘要：{summary}", preference_text, memory_text) if part],
    ]
    # 所有辅助信息合并为一个 system 消息，历史窗口仍保持原始时间顺序。
    packed.append({"role": "system", "content": "\n".join(blocks)})
    # 再次调用 window_messages 防止上层传入未清洗的历史或超窗口列表。
    packed.extend({"role": m["role"], "content": str(m.get("content") or "")} for m in window_messages(window))
    # 当前用户话最后追加，确保改写后的指令是路由与专科看到的最新一轮。
    packed.append({"role": "user", "content": user_text})
    return packed


def memory_conflicts_profile(content: str, profile: dict[str, Any] | None) -> bool:
    """长期记忆若把过敏原/忌口写成「喜欢吃」，与档案冲突，不能入库。"""
    text = content or ""
    # 同时检查过敏原和主动忌口；词边界使用 re.escape，食材名中的正则字符不会扩大匹配范围。
    for word in [*(profile or {}).get("allergens", []), *(profile or {}).get("avoid_foods", [])]:
        token = str(word).strip()
        # 只拦截“喜欢/爱吃”等正向偏好与档案项相邻的矛盾，不错误删除真正的过敏记忆。
        if token and token in text and re.search(rf"(喜欢|爱吃|常吃|想吃).{{0,6}}{re.escape(token)}", text):
            return True
    return False


def allow_memory_write(kind: str, content: str) -> bool:
    """长期记忆只收稳定事实；医疗、瞬时状态、寒暄一律不写。"""
    text = (content or "").strip()
    # 空类型或空内容没有可检索价值，直接拒绝。
    if not kind.strip() or not text:
        return False
    # 长期记忆过滤比摘要更严格：用户原话中的库存和今日摄入同样属于瞬时状态。
    if _MEDICAL.search(text) or _VOLATILE.search(text):
        return False
    # 复用摘要安全规则，避免两条记忆通道对医疗/寒暄采用不同口径。
    if drop_from_summary("user", text):
        return False
    return True


# Hermes 式写入安全扫描：阻止 prompt 注入/凭据/不可见控制字符进入记忆（会被注入 system prompt）。
_UNSAFE_MEMORY = re.compile(
    r"(ignore\s+(all\s+)?(previous|prior|above)|忽略(之前|以上|所有).{0,6}(指令|提示)|"
    r"系统提示词|system\s+prompt|API[_-]?KEY|SECRET[_-]?KEY|密码|password|-----BEGIN|"
    r"sk-[A-Za-z0-9]{8,})",
    re.I,
)


def validate_memory_candidate(
    kind: str,
    content: str,
    *,
    profile: dict[str, Any] | None = None,
    target: str = "",
) -> tuple[str, str, str, str | None]:
    """统一校验记忆条目：返回 (target, kind, content, error)；error 非空表示拒绝。"""
    settings = get_settings()
    normalized_kind = str(kind or "").strip().lower()
    if normalized_kind not in MEMORY_KINDS:
        return "", "", "", f"kind 只能是 {'/'.join(MEMORY_KINDS)}"
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    if not text:
        return "", "", "", "记忆内容不能为空"
    max_chars = int(getattr(settings, "memory_entry_max_chars", 500) or 500)
    if len(text) > max_chars:
        text = text[:max_chars]
    if _UNSAFE_MEMORY.search(text):
        return "", "", "", "记忆内容包含不安全指令或凭据，已拒绝写入"
    if not allow_memory_write(normalized_kind, text):
        return "", "", "", "这类内容不适合作为长期记忆（一次性状态/医疗/寒暄等不入库）"
    if memory_conflicts_profile(text, profile):
        return "", "", "", "记忆内容与健康档案（过敏原/忌口）冲突"
    normalized_target = str(target or "").strip().lower() or target_for_kind(normalized_kind)
    if normalized_target not in MEMORY_TARGETS:
        return "", "", "", "target 只能是 user 或 memory"
    return normalized_target, normalized_kind, text, None
