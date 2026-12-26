"""长期记忆条目操作：后台反思与 Agent 记忆工具共用的 add/replace/remove 落地逻辑。

只做校验与仓储调用，不直接接触 HTTP / LLM；失败以结果字典返回，由调用方决定提示模型或记日志。
"""

from __future__ import annotations

import re
from typing import Any

from app.agents.memory.memory import merged_avoid_foods, memory_usage_breakdown, target_for_kind, validate_memory_candidate
from app.modules.assistant.repository import AssistantRepository

_EXPLICIT = re.compile(
    r"(记住|记一下|记下|以后|不吃|不要放|不要加|忌口|过敏|我喜欢|爱吃|讨厌|不喜欢|习惯)"
)
_ALLERGY = re.compile(r"过敏")
_HEALTH = re.compile(r"(糖尿病|高血压|孕期|怀孕|进食障碍|医嘱|医生让|用药|乳糖不耐|乳制品敏感)")
_BODY = re.compile(
    r"(身高|体重|活动量|饮食目标|均衡饮食|科学减脂|控糖|三高|备孕|"
    r"\d+(\.\d+)?\s*(cm|厘米|kg|公斤|斤))"
)
_AUTO = re.compile(r"(以后自动|自动帮我|自动订)")
_GOAL = re.compile(r"(减脂|增肌|减重|目标改|改成.*目标)")
_AVOID = re.compile(r"(不吃|不要放|不要加|忌口|讨厌|不喜欢)")
_TASTE = re.compile(r"(喜欢|爱吃|口味|清淡|少油|少盐|少糖)")
_HABIT = re.compile(r"(习惯|每天|总是|一般我|工作日|晚餐希望)")


def _entry(row: Any) -> dict[str, Any]:
    return {
        "id": int(getattr(row, "id", 0) or 0),
        "target": str(getattr(row, "target", "") or ""),
        "kind": str(getattr(row, "kind", "") or ""),
        "content": str(getattr(row, "content", "") or ""),
        "status": str(getattr(row, "status", "") or "active"),
        "source": str(getattr(row, "source", "") or "explicit"),
        "sensitivity": str(getattr(row, "sensitivity", "") or "preference"),
    }


def _error(action: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "action": action, "error": code, "message": message, **extra}


def classify_memory_text(content: str, kind: str = "", target: str = "") -> dict[str, str]:
    """从一句话判断记忆类别、通道和敏感级别；身体指标单独标出，不进文本记忆。"""
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    raw_kind = str(kind or "").strip().lower()
    if _BODY.search(text) and not _ALLERGY.search(text) and not _AVOID.search(text):
        return {"route": "profile", "kind": "other", "target": "user", "sensitivity": "preference"}
    if _ALLERGY.search(text) or _HEALTH.search(text):
        sensitivity = "safety" if _ALLERGY.search(text) else "health"
        return {"route": "confirm", "kind": "avoid", "target": "user", "sensitivity": sensitivity}
    if _AUTO.search(text) or _GOAL.search(text):
        return {"route": "confirm", "kind": raw_kind or "other", "target": "memory", "sensitivity": "health"}
    if raw_kind in {"taste", "avoid", "habit", "other"}:
        guessed = raw_kind
    elif _AVOID.search(text):
        guessed = "avoid"
    elif _HABIT.search(text):
        guessed = "habit"
    elif _TASTE.search(text):
        guessed = "taste"
    else:
        guessed = "other"
    guessed_target = str(target or "").strip().lower() or target_for_kind(guessed)
    return {"route": "save", "kind": guessed, "target": guessed_target, "sensitivity": "preference"}


def user_stated_explicitly(user_text: str, content: str) -> bool:
    text = str(user_text or "").strip()
    if not text:
        return False
    if _EXPLICIT.search(text):
        return True
    needle = re.sub(r"\s+", "", str(content or ""))
    hay = re.sub(r"\s+", "", text)
    return bool(needle) and needle in hay


def memory_conflicts_existing(content: str, rows: list[Any]) -> bool:
    """新内容和已生效记忆对同一对象一个说喜欢、一个说不吃，视为冲突。"""
    text = str(content or "")
    incoming_avoid = bool(_AVOID.search(text) or _ALLERGY.search(text))
    incoming_taste = bool(_TASTE.search(text)) and not incoming_avoid
    tokens = [tok for tok in re.findall(r"[\u4e00-\u9fff]{2,}", text) if tok not in {"喜欢", "不吃", "忌口", "过敏"}]
    for row in rows or []:
        old = str(getattr(row, "content", "") or (row.get("content") if isinstance(row, dict) else "") or "")
        if not any(tok in old for tok in tokens):
            continue
        old_avoid = bool(_AVOID.search(old) or _ALLERGY.search(old))
        old_taste = bool(_TASTE.search(old)) and not old_avoid
        if (incoming_avoid and old_taste) or (incoming_taste and old_avoid):
            return True
    return False


def decide_memory_write(
    *,
    op: dict[str, Any],
    user_text: str = "",
    source: str = "chat",
    rows: list[Any] | None = None,
    confirmed: bool = False,
) -> dict[str, str]:
    """写入分流：save 直接生效，candidate 进候选箱，confirm 先确认，profile 改档案。"""
    action = str(op.get("action") or "add").strip().lower()
    content = str(op.get("content") or op.get("old_text") or "")
    classified = classify_memory_text(content, str(op.get("kind") or ""), str(op.get("target") or ""))
    if classified["route"] == "profile":
        return classified
    if confirmed:
        classified["route"] = "save"
        return classified
    if classified["route"] == "confirm":
        return classified
    if action in {"replace", "remove"} and user_stated_explicitly(user_text, str(op.get("old_text") or content)):
        classified["route"] = "save"
        return classified
    if memory_conflicts_existing(content, rows or []) and not user_stated_explicitly(user_text, content):
        classified["route"] = "confirm"
        return classified
    if source == "reflect" or not user_stated_explicitly(user_text, content):
        # 记忆中心手输视为明确添加；对话里没说清楚的，只进候选。
        if source == "manual":
            classified["route"] = "save"
            return classified
        classified["route"] = "candidate"
        return classified
    classified["route"] = "save"
    return classified


def apply_memory_operation(
    repo: AssistantRepository,
    *,
    user_id: int,
    profile: dict[str, Any] | None,
    op: dict[str, Any],
    source_session_id: str = "",
    status: str = "active",
    source: str = "explicit",
    sensitivity: str = "",
) -> dict[str, Any]:
    """执行一条记忆操作，返回 {ok, action, entry|error, usage}；任何异常不冒泡到主回答。"""
    action = str(op.get("action") or "").strip().lower()
    target = str(op.get("target") or "").strip().lower()
    try:
        if action == "add":
            kind = str(op.get("kind") or "")
            classified = classify_memory_text(str(op.get("content") or ""), kind, target)
            if classified["route"] == "profile":
                return _error("add", "profile_fact", "身高、体重、目标和活动量请改健康档案，不要记成普通记忆")
            use_kind = kind or classified["kind"]
            use_target = target or classified["target"]
            norm_target, norm_kind, content, err = validate_memory_candidate(
                use_kind, str(op.get("content") or ""), profile=profile, target=use_target
            )
            if err:
                return _error("add", "invalid", err, usage=repo.memory_usage(user_id))
            row, repo_err = repo.add_memory(
                user_id=user_id,
                target=norm_target,
                kind=norm_kind,
                content=content,
                source_session_id=source_session_id,
                status=status,
                source=source,
                sensitivity=sensitivity or classified["sensitivity"],
            )
            if row is None:
                err = repo_err or {"error": "add_failed", "message": "记忆写入失败"}
                return _error("add", str(err.get("error") or "add_failed"), str(err.get("message") or "记忆写入失败"), **{k: v for k, v in err.items() if k not in {"error", "message", "usage"}}, usage=err.get("usage") or repo.memory_usage(user_id))
            saved = status != "candidate"
            return {
                "ok": True,
                "action": "add",
                "entry": _entry(row),
                "usage": repo.memory_usage(user_id),
                "message": f"已记住：{content}" if saved else f"已放入待确认：{content}",
                "notice": saved,
            }

        if action == "replace":
            old_text = re.sub(r"\s+", " ", str(op.get("old_text") or "")).strip()
            content = str(op.get("content") or "").strip()
            if not old_text:
                return _error("replace", "old_text_required", "replace 需要提供 old_text 定位旧条目")
            if not content:
                return _error("replace", "content_required", "replace 需要提供新的 content")
            raw_kind = str(op.get("kind") or "").strip().lower()
            check_kind = raw_kind or "other"
            # 先按内容安全/冲突规则校验；target/kind 留空时由 repo 沿用旧条目属性。
            checked_target, checked_kind, checked_content, err = validate_memory_candidate(
                check_kind, content, profile=profile, target=target
            )
            if err:
                return _error("replace", "invalid", err, usage=repo.memory_usage(user_id))
            row, repo_err = repo.replace_memory(
                user_id=user_id,
                old_text=old_text,
                content=checked_content,
                target=target if target else "",
                kind=raw_kind or "",
                source_session_id=source_session_id,
            )
            if row is None:
                err = repo_err or {"error": "replace_failed", "message": "记忆替换失败"}
                return _error("replace", str(err.get("error") or "replace_failed"), str(err.get("message") or "记忆替换失败"), **{k: v for k, v in err.items() if k not in {"error", "message", "usage"}}, usage=err.get("usage") or repo.memory_usage(user_id))
            return {
                "ok": True,
                "action": "replace",
                "entry": _entry(row),
                "usage": repo.memory_usage(user_id),
                "message": f"已更新记忆：{checked_content}",
            }

        if action == "remove":
            old_text = re.sub(r"\s+", " ", str(op.get("old_text") or "")).strip()
            if not old_text:
                return _error("remove", "old_text_required", "remove 需要提供 old_text 定位旧条目")
            row, repo_err = repo.remove_memory(user_id=user_id, old_text=old_text, target=target)
            if row is None:
                err = repo_err or {"error": "remove_failed", "message": "记忆删除失败"}
                return _error("remove", str(err.get("error") or "remove_failed"), str(err.get("message") or "记忆删除失败"), **{k: v for k, v in err.items() if k not in {"error", "message", "usage"}}, usage=err.get("usage") or repo.memory_usage(user_id))
            return {
                "ok": True,
                "action": "remove",
                "entry": _entry(row),
                "usage": repo.memory_usage(user_id),
                "message": f"已删除记忆：{old_text}",
            }

        return _error(action or "unknown", "invalid_action", "action 只能是 add / replace / remove", usage=repo.memory_usage(user_id))
    except Exception as exc:  # noqa: BLE001
        return _error(action or "unknown", "exception", f"记忆操作失败：{exc}", usage=repo.memory_usage(user_id))


def apply_memory_operations(
    repo: AssistantRepository,
    *,
    user_id: int,
    profile: dict[str, Any] | None,
    ops: list[dict[str, Any]],
    source_session_id: str = "",
) -> list[dict[str, Any]]:
    """批量执行反思输出的操作；逐条返回结果，不因单条失败中断其余操作。"""
    return [
        apply_memory_operation(
            repo, user_id=user_id, profile=profile, op=op, source_session_id=source_session_id
        )
        for op in (ops or [])
        if isinstance(op, dict)
    ]


def hidden_body_memory(content: str) -> bool:
    text = str(content or "")
    return bool(_BODY.search(text)) and not _ALLERGY.search(text) and not _AVOID.search(text)


def profile_with_live_avoids(session: Any, user_id: int, profile: dict[str, Any] | None) -> dict[str, Any]:
    """每轮把已生效忌口记忆并进档案副本，修改后当前会话下一轮就能过滤。"""
    merged = dict(profile or {})
    rows = AssistantRepository(session).list_memories(int(user_id), limit=200)
    merged["avoid_foods"] = merged_avoid_foods(merged, rows)
    return merged


def _card_payload(row: Any) -> dict[str, Any]:
    item = _entry(row)
    item["updated_at"] = row.updated_at.isoformat() if getattr(row, "updated_at", None) else ""
    item["source_label"] = "根据记录推断" if item["source"] == "inferred" else "你明确告诉我的"
    item["status_label"] = "待确认" if item["status"] == "candidate" else "已确认"
    return item


def memory_center_payload(repo: AssistantRepository, user_id: int, profile: dict[str, Any]) -> dict[str, Any]:
    """记忆中心分组数据：安全、口味、候选；身体指标由调用方附上档案。"""
    active = [row for row in repo.list_memories(user_id, limit=200) if not hidden_body_memory(row.content)]
    candidates = repo.list_memory_rows(user_id, statuses=("candidate",), limit=200)
    safety: list[dict[str, Any]] = []
    taste: list[dict[str, Any]] = []
    for allergen in profile.get("allergens") or []:
        name = str(allergen).strip()
        if name:
            safety.append(
                {
                    "id": f"profile-allergen-{name}",
                    "content": f"{name}过敏",
                    "kind": "avoid",
                    "sensitivity": "safety",
                    "source": "explicit",
                    "source_label": "你明确告诉我的",
                    "status": "active",
                    "status_label": "已确认",
                    "updated_at": str(profile.get("updated_at") or ""),
                    "profile_field": "allergens",
                    "readonly": True,
                }
            )
    seen_safety = {item["content"] for item in safety}
    allergen_names = [str(name).strip() for name in (profile.get("allergens") or []) if str(name).strip()]
    for row in active:
        item = _card_payload(row)
        allergy = item["sensitivity"] == "safety" or "过敏" in item["content"]
        if allergy and any(name in item["content"] for name in allergen_names):
            continue
        if allergy or item["kind"] == "avoid" or item["sensitivity"] == "health":
            if item["content"] not in seen_safety:
                if item["kind"] == "avoid" and not allergy and item["sensitivity"] != "health":
                    item["tone"] = "taste_avoid"
                safety.append(item)
                seen_safety.add(item["content"])
            continue
        taste.append(item)
    for food in profile.get("avoid_foods") or []:
        name = str(food).strip()
        label = f"不吃{name}"
        if name and not any(name in item["content"] for item in safety):
            safety.append(
                {
                    "id": f"profile-avoid-{name}",
                    "content": label,
                    "kind": "avoid",
                    "sensitivity": "preference",
                    "tone": "taste_avoid",
                    "source": "explicit",
                    "source_label": "你明确告诉我的",
                    "status": "active",
                    "status_label": "已确认",
                    "updated_at": str(profile.get("updated_at") or ""),
                    "profile_field": "avoid_foods",
                    "readonly": True,
                }
            )
    return {
        "safety": safety,
        "taste": taste,
        "candidates": [_card_payload(row) for row in candidates],
        "entries": [_card_payload(row) for row in active],
        "usage": memory_usage_breakdown(active),
        "candidate_count": len(candidates),
    }


def memory_entries_payload(repo: AssistantRepository, user_id: int) -> dict[str, Any]:
    """兼容旧调用：只返回生效条目。记忆中心请用 memory_center_payload。"""
    rows = repo.list_memories(user_id, limit=200)
    return {
        "entries": [
            {
                **(_entry(row)),
                "source_session_id": str(getattr(row, "source_session_id", "") or ""),
                "updated_at": getattr(row, "updated_at", None).isoformat() if getattr(row, "updated_at", None) else "",
            }
            for row in rows
        ],
        "usage": memory_usage_breakdown(rows),
    }
