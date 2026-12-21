from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agents.memory import (
    checkpoint_thread_id,
    clear_session,
    load_session,
    memories_text,
    memory_conflicts_profile,
    needs_summary,
    pack_model_messages,
    profile_preference_text,
    profile_safety_text,
    save_session,
    window_messages,
)
from app.agents.orchestrator import (
    pending_interrupt,
    resume_assistant,
    resume_assistant_stream,
    run_assistant,
    stream_assistant,
)
from app.agents.recall import reflect_memories, summarize_session
from app.common.exceptions import AppException
from app.common.sse import delta_event, done_event, interrupt_event, result_event
from app.infra.tables import AssistantMessage, AssistantSession
from app.modules.assistant.repository import AssistantRepository
from app.modules.assistant.tools import build_assistant_tools, last_plan_draft, preview_log_meal
from app.modules.fridge.service import FridgeService
from app.modules.meal_plan.service import MealPlanService
from app.modules.meals.service import MealService
from app.modules.profile.service import ProfileService


def _not_found() -> AppException:
    return AppException("会话不存在", code=40400, status_code=404)


def _pending_block() -> AppException:
    return AppException("请先确认或取消当前修改", code=40900, status_code=409)


class AssistantService:
    def __init__(self, session: Session, checkpointer: Any = None) -> None:
        self.session = session
        self.repo = AssistantRepository(session)
        self.checkpointer = checkpointer

    def create_session(self, user_id: int, title: str | None = None) -> dict[str, Any]:
        row = AssistantSession(
            id=str(uuid4()),
            user_id=user_id,
            title=(title or "新对话").strip() or "新对话",
            created_by=user_id,
            updated_by=user_id,
        )
        self.repo.create_session(row)
        return self._session_out(row)

    def list_sessions(self, user_id: int) -> list[dict[str, Any]]:
        return [self._session_out(row) for row in self.repo.list_sessions(user_id)]

    def get_history(self, user_id: int, session_id: str) -> dict[str, Any]:
        row = self.repo.get_owned(user_id, session_id)
        if row is None:
            raise _not_found()
        messages = []
        for msg in self.repo.list_messages(user_id, session_id):
            item: dict[str, Any] = {"role": msg.role, "content": msg.content}
            if msg.role == "assistant":
                try:
                    item["sources"] = json.loads(msg.sources_json or "[]")
                except json.JSONDecodeError:
                    item["sources"] = []
            messages.append(item)
        return {"session_id": row.id, "title": row.title, "messages": messages}

    async def get_pending(self, user_id: int, session_id: str) -> dict[str, Any] | None:
        row = self.repo.get_owned(user_id, session_id)
        if row is None:
            raise _not_found()
        pending = await pending_interrupt(
            user_id=user_id,
            session_id=row.id,
            tools=build_assistant_tools(self.session, user_id),
            checkpointer=self.checkpointer,
            thread_id=checkpoint_thread_id(user_id, row.id),
        )
        return self._enrich_interrupt(user_id, pending)

    async def _ensure_no_pending(self, user_id: int, session_id: str) -> None:
        pending = await self.get_pending(user_id, session_id)
        if pending:
            raise _pending_block()

    async def delete_session(self, user_id: int, session_id: str) -> None:
        row = self.repo.get_owned(user_id, session_id)
        if row is None:
            raise _not_found()
        self.repo.soft_delete_session(row)
        clear_session(user_id, session_id)
        if self.checkpointer is not None:
            await self.checkpointer.adelete_thread(checkpoint_thread_id(user_id, session_id))

    def _begin_turn(
        self,
        user_id: int,
        message: str,
        forced_intent: str | None,
        session_id: str | None,
    ) -> dict[str, Any]:
        row = self._ensure_session(user_id, session_id)
        thread_id = checkpoint_thread_id(user_id, row.id)
        tools = build_assistant_tools(self.session, user_id)

        history_rows = self.repo.list_messages(user_id, row.id)
        history = [{"id": m.id, "role": m.role, "content": m.content} for m in history_rows]
        cached = load_session(user_id, row.id)
        window_src = history or cached["messages"]

        profile = ProfileService(self.session).get_profile(user_id)
        intent_hint = forced_intent or ""
        need_pref = intent_hint != "guide"
        window = window_messages(window_src)
        # 中断后续跑：账本里可能已有本轮用户问题，避免窗口里再拼一遍
        if window and window[-1].get("role") == "user" and window[-1].get("content") == message:
            window = window[:-1]
        packed = pack_model_messages(
            window=window,
            user_text=message,
            safety_text=profile_safety_text(profile),
            summary=row.summary if needs_summary(len(history)) or bool(row.summary) else "",
            preference_text=profile_preference_text(profile) if need_pref else "",
            memory_text=memories_text(
                [{"kind": m.kind, "content": m.content} for m in self.repo.list_memories(user_id)]
            )
            if need_pref
            else "",
        )

        last = history[-1] if history else None
        already_asked = bool(last and last["role"] == "user" and last["content"] == message)
        if not already_asked:
            self.repo.add_message(
                AssistantMessage(
                    session_id=row.id,
                    user_id=user_id,
                    role="user",
                    content=message,
                    created_by=user_id,
                    updated_by=user_id,
                )
            )
        return {
            "row": row,
            "thread_id": thread_id,
            "tools": tools,
            "packed": packed,
            "cached": cached,
            "profile": profile,
        }

    def _finish_turn(
        self,
        *,
        user_id: int,
        message: str,
        ctx: dict[str, Any],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        row = ctx["row"]
        profile = ctx["profile"]
        answer = str(result.get("answer") or "")
        sources = list(result.get("sources") or [])
        active = str(result.get("active_workflow") or "")
        previous = str(row.active_workflow or "")

        self.repo.add_message(
            AssistantMessage(
                session_id=row.id,
                user_id=user_id,
                role="assistant",
                content=answer,
                sources_json=json.dumps(sources, ensure_ascii=False),
                created_by=user_id,
                updated_by=user_id,
            )
        )
        if row.title == "新对话" and message:
            row.title = message[:20]
        row.active_workflow = active
        row.previous_workflow = previous
        row.updated_by = user_id
        self.session.flush()

        all_msgs = [
            {"id": m.id, "role": m.role, "content": m.content}
            for m in self.repo.list_messages(user_id, row.id)
        ]
        save_session(
            user_id,
            row.id,
            messages=window_messages(all_msgs),
            active_workflow=active,
            previous_workflow=previous,
        )
        self._maybe_summarize(row, all_msgs)
        latest_profile = ProfileService(self.session).get_profile(user_id)
        self._discard_conflict_memories(user_id, latest_profile)
        self._maybe_remember(user_id, row.id, message, answer, latest_profile)

        return {
            "answer": answer,
            "intent": result.get("intent") or active or "guide",
            "active_workflow": active,
            "sources": sources,
            "meta": result.get("meta") or {},
            "session_id": row.id,
        }

    async def chat(
        self,
        user_id: int,
        message: str,
        forced_intent: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        if session_id:
            await self._ensure_no_pending(user_id, session_id)
        ctx = self._begin_turn(user_id, message, forced_intent, session_id)
        row = ctx["row"]
        cached = ctx["cached"]
        result = await run_assistant(
            user_id=user_id,
            session_id=row.id,
            packed_messages=ctx["packed"],
            forced_intent=forced_intent,
            tools=ctx["tools"],
            previous_workflow=row.previous_workflow or cached.get("previous_workflow") or "",
            active_workflow=row.active_workflow or cached.get("active_workflow") or "",
            checkpointer=self.checkpointer,
            thread_id=ctx["thread_id"],
        )
        if result.get("interrupted"):
            return {
                "interrupted": True,
                "interrupt": self._enrich_interrupt(user_id, result.get("interrupt") or {}),
                "session_id": row.id,
                "answer": "",
            }
        return self._finish_turn(user_id=user_id, message=message, ctx=ctx, result=result)

    async def chat_stream(
        self,
        user_id: int,
        message: str,
        forced_intent: str | None = None,
        session_id: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        if session_id:
            await self._ensure_no_pending(user_id, session_id)
        ctx = self._begin_turn(user_id, message, forced_intent, session_id)
        row = ctx["row"]
        cached = ctx["cached"]
        result: dict[str, Any] = {}
        interrupted = False
        async for kind, data in stream_assistant(
            user_id=user_id,
            session_id=row.id,
            packed_messages=ctx["packed"],
            forced_intent=forced_intent,
            tools=ctx["tools"],
            previous_workflow=row.previous_workflow or cached.get("previous_workflow") or "",
            active_workflow=row.active_workflow or cached.get("active_workflow") or "",
            checkpointer=self.checkpointer,
            thread_id=ctx["thread_id"],
        ):
            if kind == "delta":
                yield delta_event(str(data))
            elif kind == "interrupt":
                interrupted = True
                yield interrupt_event({**(self._enrich_interrupt(user_id, data or {})), "session_id": row.id})
            elif kind == "result":
                result = data
        if interrupted:
            yield done_event()
            return
        payload = self._finish_turn(user_id=user_id, message=message, ctx=ctx, result=result)
        yield result_event(payload)
        yield done_event()

    def _last_user_text(self, user_id: int, session_id: str) -> str:
        rows = self.repo.list_messages(user_id, session_id)
        for msg in reversed(rows):
            if msg.role == "user":
                return msg.content
        return ""

    async def resume(
        self,
        user_id: int,
        session_id: str,
        decisions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        row = self.repo.get_owned(user_id, session_id)
        if row is None:
            raise _not_found()
        pending = await self.get_pending(user_id, session_id)
        if not pending:
            raise AppException("当前没有待确认的修改", code=40000, status_code=400)
        result = await resume_assistant(
            user_id=user_id,
            session_id=row.id,
            decisions=self._normalize_decisions(user_id, decisions, pending),
            tools=build_assistant_tools(self.session, user_id),
            previous_workflow=row.previous_workflow or "",
            checkpointer=self.checkpointer,
            thread_id=checkpoint_thread_id(user_id, row.id),
        )
        if result.get("interrupted"):
            return {
                "interrupted": True,
                "interrupt": self._enrich_interrupt(user_id, result.get("interrupt") or {}),
                "session_id": row.id,
                "answer": "",
            }
        ctx = {
            "row": row,
            "profile": ProfileService(self.session).get_profile(user_id),
        }
        return self._finish_turn(
            user_id=user_id,
            message=self._last_user_text(user_id, row.id),
            ctx=ctx,
            result=result,
        )

    async def resume_stream(
        self,
        user_id: int,
        session_id: str,
        decisions: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        row = self.repo.get_owned(user_id, session_id)
        if row is None:
            raise _not_found()
        pending = await self.get_pending(user_id, session_id)
        if not pending:
            raise AppException("当前没有待确认的修改", code=40000, status_code=400)
        result: dict[str, Any] = {}
        interrupted = False
        async for kind, data in resume_assistant_stream(
            user_id=user_id,
            session_id=row.id,
            decisions=self._normalize_decisions(user_id, decisions, pending),
            tools=build_assistant_tools(self.session, user_id),
            previous_workflow=row.previous_workflow or "",
            checkpointer=self.checkpointer,
            thread_id=checkpoint_thread_id(user_id, row.id),
        ):
            if kind == "delta":
                yield delta_event(str(data))
            elif kind == "interrupt":
                interrupted = True
                yield interrupt_event({**(self._enrich_interrupt(user_id, data or {})), "session_id": row.id})
            elif kind == "result":
                result = data
        if interrupted:
            yield done_event()
            return
        ctx = {
            "row": row,
            "profile": ProfileService(self.session).get_profile(user_id),
        }
        payload = self._finish_turn(
            user_id=user_id,
            message=self._last_user_text(user_id, row.id),
            ctx=ctx,
            result=result,
        )
        yield result_event(payload)
        yield done_event()

    def _plan_draft(self, raw: Any) -> dict[str, Any]:
        draft = raw
        if isinstance(draft, str):
            try:
                draft = json.loads(draft)
            except json.JSONDecodeError:
                draft = {}
        return draft if isinstance(draft, dict) else {}

    def _normalize_decisions(
        self, user_id: int, decisions: list[dict[str, Any]], pending: dict[str, Any]
    ) -> list[dict[str, Any]]:
        requests = list(pending.get("action_requests") or [])
        if requests and len(decisions) != len(requests):
            raise AppException("确认项数量不匹配", code=40000, status_code=400)
        out: list[dict[str, Any]] = []
        for item in decisions:
            kind = str(item.get("type") or "")
            if kind not in {"approve", "edit", "reject"}:
                raise AppException("只支持确认、修改或取消", code=40000, status_code=400)
            req = requests[len(out)] if len(out) < len(requests) else {}
            row: dict[str, Any] = {"type": kind}
            if kind == "reject" and item.get("message"):
                row["message"] = str(item.get("message"))
            if kind == "edit":
                edited = item.get("edited_action") or {}
                name = str(edited.get("name") or "")
                args = edited.get("args")
                expected = str(req.get("name") or "")
                if not name or not isinstance(args, dict) or (expected and name != expected):
                    raise AppException("修改内容无效", code=40000, status_code=400)
                row["edited_action"] = {"name": name, "args": args}
            if str(req.get("name") or "") == "save_meal_plan" and kind in {"approve", "edit"}:
                args = (row.get("edited_action") or {}).get("args") or dict(req.get("args") or {})
                draft = self._plan_draft(args.get("draft"))
                if not draft.get("days"):
                    draft = last_plan_draft(user_id) or draft
                if draft.get("days"):
                    # HITL approve 会执行模型原来的参数；方案卡必须以确认时的草稿为准。
                    row = {
                        "type": "edit",
                        "edited_action": {"name": "save_meal_plan", "args": {"draft": draft}},
                    }
            out.append(row)
        return out

    def _enrich_interrupt(self, user_id: int, payload: dict[str, Any] | None) -> dict[str, Any] | None:
        if not payload:
            return payload
        requests = []
        for req in payload.get("action_requests") or []:
            item = dict(req)
            args = item.get("args") or {}
            if item.get("name") == "add_fridge_item":
                if not str(args.get("name") or "").strip():
                    item["missing_target"] = True
            if item.get("name") == "patch_profile":
                if not any(value is not None for value in args.values()):
                    item["missing_target"] = True
            if item.get("name") == "log_meal":
                foods = args.get("foods") or []
                if isinstance(foods, str):
                    try:
                        foods = json.loads(foods)
                    except json.JSONDecodeError:
                        foods = []
                if not foods:
                    item["missing_target"] = True
                else:
                    try:
                        item["nutrition_preview"] = preview_log_meal(
                            self.session,
                            user_id,
                            foods,
                            str(args.get("meal_type") or "lunch"),
                        )
                    except Exception:  # noqa: BLE001
                        pass
            if item.get("name") in {"update_fridge_item", "delete_fridge_item"}:
                item_id = args.get("item_id")
                current = None
                if item_id is not None:
                    try:
                        current = next(
                            (
                                row
                                for row in FridgeService(self.session).list_with_expiry(user_id=user_id)["items"]
                                if int(row["id"]) == int(item_id)
                            ),
                            None,
                        )
                    except (TypeError, ValueError):
                        current = None
                if current:
                    item["current"] = current
                else:
                    item["missing_target"] = True
            if item.get("name") in {"clone_meal", "delete_meal"}:
                meal_id = args.get("meal_id")
                row = None
                if meal_id is not None:
                    try:
                        row = MealService(self.session).repo.get_by_id(int(meal_id), user_id=user_id)
                    except (TypeError, ValueError):
                        row = None
                if row is not None:
                    item["current"] = {
                        "meal_id": row.id,
                        "meal_type": row.meal_type,
                        "items": [{"name": it.name} for it in row.items if not it.is_deleted],
                    }
                else:
                    item["missing_target"] = True
            if item.get("name") == "save_meal_plan":
                draft = self._plan_draft(args.get("draft"))
                if not draft.get("days"):
                    recovered = last_plan_draft(user_id)
                    if recovered:
                        draft = recovered
                        item["args"] = {**args, "draft": recovered}
                if not draft.get("days"):
                    item["missing_target"] = True
            if item.get("name") == "apply_replace_plan_item":
                plan_id = args.get("item_id")
                draft = args.get("draft")
                if isinstance(draft, str):
                    try:
                        draft = json.loads(draft)
                    except json.JSONDecodeError:
                        draft = {}
                current = None
                if plan_id is not None:
                    try:
                        plan_item, _plan = MealPlanService(self.session)._owned_item(user_id, int(plan_id))
                        current = {
                            "item_id": plan_item.id,
                            "day_index": plan_item.day_index,
                            "meal_type": plan_item.meal_type,
                            "dish_name": plan_item.dish_name,
                        }
                    except Exception:  # noqa: BLE001
                        current = None
                if current and isinstance(draft, dict) and draft.get("dish_name"):
                    item["current"] = current
                else:
                    item["missing_target"] = True
            requests.append(item)
        return {**payload, "action_requests": requests}

    def _discard_conflict_memories(self, user_id: int, profile: dict[str, Any]) -> None:
        for row in self.repo.list_memories(user_id, limit=50):
            if memory_conflicts_profile(row.content or "", profile):
                self.repo.discard_memory(row)

    def _ensure_session(self, user_id: int, session_id: str | None) -> AssistantSession:
        sid = (session_id or "").strip()
        if not sid:
            created = self.create_session(user_id)
            row = self.repo.get_owned(user_id, created["session_id"])
            assert row is not None
            return row
        row = self.repo.get_owned(user_id, sid)
        if row is None:
            raise _not_found()
        return row

    def _maybe_summarize(self, row: AssistantSession, messages: list[dict[str, Any]]) -> None:
        if not needs_summary(len(messages)):
            return
        older = messages[: -24]
        pending = [m for m in older if int(m.get("id") or 0) > int(row.summarized_until_id or 0)]
        if not pending and row.summary:
            return
        row.summary = summarize_session(row.summary, pending or older)
        if older:
            row.summarized_until_id = int(older[-1].get("id") or row.summarized_until_id or 0)
        self.session.flush()

    def _maybe_remember(
        self,
        user_id: int,
        session_id: str,
        user_text: str,
        assistant_text: str,
        profile: dict[str, Any],
    ) -> None:
        for item in reflect_memories(user_text=user_text, assistant_text=assistant_text, profile=profile):
            self.repo.upsert_memory(
                user_id=user_id,
                kind=item["kind"],
                content=item["content"],
                source_session_id=session_id,
            )

    @staticmethod
    def _session_out(row: AssistantSession) -> dict[str, Any]:
        return {
            "session_id": row.id,
            "title": row.title,
            "updated_at": row.updated_at.isoformat() if row.updated_at else "",
        }
