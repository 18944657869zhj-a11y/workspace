"""长期记忆工具：让模型在对话中按 Hermes 风格维护有界记忆条目。

提供 add/replace/remove。明确的低风险事实直接写入；推断进候选箱；过敏和健康限制先确认。
写入前后走与后台反思相同的安全/档案冲突/容量/重复校验；失败返回可读 JSON，不阻断主回答。
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool
from langgraph.types import interrupt

from app.agents.kernel.context import current_state
from app.agents.kernel.runtime import last_user_text
from app.agents.memory.memory import push_memory_notice
from app.agents.observability.events import step
from app.agents.writes.flow import _resume_decisions
from app.agents.writes.messages import _card
from app.infra.db import SessionProvider, open_session
from app.modules.assistant.memory_ops import apply_memory_operation, classify_memory_text, decide_memory_write
from app.modules.assistant.repository import AssistantRepository
from app.modules.profile.service import ProfileService
from app.tools.common import json_tool


def _allergen_name(content: str) -> str:
    text = str(content or "").replace("对", "").replace("过敏", "").strip(" ：:，,。")
    return text


def _apply_confirmed_allergy(session, user_id: int, content: str) -> dict[str, Any]:
    name = _allergen_name(content)
    if not name:
        return {"ok": False, "message": "没有识别出过敏原"}
    profile = ProfileService(session).patch_profile(user_id, {"allergens_add": [name]})
    return {"ok": True, "action": "add", "message": f"已记住：{name}过敏", "profile": {"allergens": profile.get("allergens")}}


def memory_tools(provider: SessionProvider, user_id: int) -> list[BaseTool]:
    """组装记忆管理工具；按当前请求用户/会话隔离。"""

    @tool
    async def manage_memory(
        action: str,
        target: str = "",
        kind: str = "",
        content: str = "",
        old_text: str = "",
    ) -> str:
        """管理长期记忆：action=add/replace/remove。

        用户明确说出的口味、习惯、普通忌口会直接记住；没说清楚的推断只进待确认。
        过敏、疾病和健康限制会先请用户确认。身高体重和饮食目标请改健康档案。
        replace/remove 用 old_text 填旧条目里的唯一片段。记忆已按本轮任务注入，无需读取。
        """
        state = current_state()
        uid = int(state.get("user_id") or user_id)
        sid = str(state.get("session_id") or "")
        user_text = str(state.get("user_text") or "") or last_user_text(list(state.get("messages") or []))
        op = {
            "action": action,
            "target": target,
            "kind": kind,
            "content": content,
            "old_text": old_text,
        }
        with open_session(provider) as session:
            repo = AssistantRepository(session)
            profile = ProfileService(session).get_profile(uid)
            rows = repo.list_memories(uid, limit=200)
            decision = decide_memory_write(op=op, user_text=user_text, source="chat", rows=rows)
            if decision["route"] == "profile":
                result = {
                    "ok": False,
                    "error": "profile_fact",
                    "message": "身高、体重、目标和活动量请改健康档案，不要记成普通记忆",
                }
                return json_tool(result)
            if decision["route"] == "candidate" and str(action).lower() != "add":
                return json_tool({"ok": False, "error": "needs_explicit", "message": "推断出的修改先不落库，请让用户明确说明"})
            if decision["route"] == "candidate":
                result = apply_memory_operation(
                    repo,
                    user_id=uid,
                    profile=profile,
                    op={**op, "kind": kind or decision["kind"], "target": target or decision["target"]},
                    source_session_id=sid,
                    status="candidate",
                    source="inferred",
                    sensitivity=decision["sensitivity"],
                )
                session.commit()
                result["message"] = result.get("message") or "已放入待确认"
                return json_tool(result)
            if decision["route"] == "confirm":
                card = _card(
                    "manage_memory",
                    {
                        "action": action,
                        "kind": decision["kind"],
                        "content": content or old_text,
                        "old_text": old_text,
                        "sensitivity": decision["sensitivity"],
                    },
                )
                resume = interrupt(card["interrupt"])
                decisions = _resume_decisions(resume)
                if not decisions or any(row.get("type") == "reject" for row in decisions):
                    return json_tool({"ok": False, "error": "rejected", "message": "已取消，没有写入"})
                classified = classify_memory_text(content or old_text, kind, target)
                if classified["sensitivity"] == "safety" and "过敏" in str(content or ""):
                    result = _apply_confirmed_allergy(session, uid, content)
                    session.commit()
                    if result.get("ok"):
                        push_memory_notice(
                            uid,
                            sid,
                            {"text": result["message"], "id": None, "undo": False, "safety": True},
                        )
                    return json_tool(result)
            result = apply_memory_operation(
                repo,
                user_id=uid,
                profile=profile,
                op={**op, "kind": kind or decision.get("kind") or kind, "target": target or decision.get("target") or target},
                source_session_id=sid,
                source="explicit",
                sensitivity=decision.get("sensitivity") or "preference",
            )
            session.commit()
        try:
            step("memory", action=action, ok=bool(result.get("ok")))
        except Exception:  # noqa: BLE001
            pass
        if result.get("ok") and result.get("notice"):
            entry = result.get("entry") or {}
            push_memory_notice(
                uid,
                sid,
                {
                    "text": result.get("message") or "已记住",
                    "id": entry.get("id"),
                    "undo": True,
                    "safety": decision.get("kind") == "avoid" or "过敏" in str(content or ""),
                },
            )
        result["message"] = result.get("message") or ("已更新长期记忆" if result.get("ok") else "记忆操作未生效")
        return json_tool(result)

    manage_memory.metadata = {"memory_tool": True}
    return [manage_memory]
