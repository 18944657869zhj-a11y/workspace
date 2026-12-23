"""长期记忆条目操作：后台反思与 Agent 记忆工具共用的 add/replace/remove 落地逻辑。

只做校验与仓储调用，不直接接触 HTTP / LLM；失败以结果字典返回，由调用方决定提示模型或记日志。
"""

from __future__ import annotations

import re
from typing import Any

from app.agents.memory.memory import memory_usage_breakdown, validate_memory_candidate
from app.modules.assistant.repository import AssistantRepository


def _entry(row: Any) -> dict[str, Any]:
    return {
        "id": int(getattr(row, "id", 0) or 0),
        "target": str(getattr(row, "target", "") or ""),
        "kind": str(getattr(row, "kind", "") or ""),
        "content": str(getattr(row, "content", "") or ""),
    }


def _error(action: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "action": action, "error": code, "message": message, **extra}


def apply_memory_operation(
    repo: AssistantRepository,
    *,
    user_id: int,
    profile: dict[str, Any] | None,
    op: dict[str, Any],
    source_session_id: str = "",
) -> dict[str, Any]:
    """执行一条记忆操作，返回 {ok, action, entry|error, usage}；任何异常不冒泡到主回答。"""
    action = str(op.get("action") or "").strip().lower()
    target = str(op.get("target") or "").strip().lower()
    try:
        if action == "add":
            norm_target, norm_kind, content, err = validate_memory_candidate(
                str(op.get("kind") or ""), str(op.get("content") or ""), profile=profile, target=target
            )
            if err:
                return _error("add", "invalid", err, usage=repo.memory_usage(user_id))
            row, repo_err = repo.add_memory(
                user_id=user_id,
                target=norm_target,
                kind=norm_kind,
                content=content,
                source_session_id=source_session_id,
            )
            if row is None:
                err = repo_err or {"error": "add_failed", "message": "记忆写入失败"}
                return _error("add", str(err.get("error") or "add_failed"), str(err.get("message") or "记忆写入失败"), **{k: v for k, v in err.items() if k not in {"error", "message", "usage"}}, usage=err.get("usage") or repo.memory_usage(user_id))
            return {
                "ok": True,
                "action": "add",
                "entry": _entry(row),
                "usage": repo.memory_usage(user_id),
                "message": f"已记住：{content}",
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


def memory_entries_payload(repo: AssistantRepository, user_id: int) -> dict[str, Any]:
    """前端记忆管理接口返回：条目列表 + 双通道使用率。"""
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
