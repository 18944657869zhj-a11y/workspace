"""健康助手业务服务：把 HTTP 请求、会话账本、LangGraph 图和回合后记忆串起来。

一条消息的生命周期：_begin_turn 组装打包消息并落库用户问题 → runtime 跑图
（可能 interrupt 弹写确认卡）→ _finish_turn 落库回答并刷新缓存 →
_schedule_after_turn 在回答返回后异步做会话摘要和长期记忆反思。
confirm/resume 系列则沿 checkpoint 恢复被 interrupt 的图，确认前不落库。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.infra.db import SessionProvider, open_session, session_scope
from app.agents.memory import (
    checkpoint_thread_id,
    clear_memory_snapshot,
    clear_session,
    load_session,
    memories_text,
    memory_conflicts_profile,
    needs_summary,
    pack_model_messages,
    pop_memory_notices,
    profile_preference_text,
    profile_safety_text,
    save_session,
    select_memories_for_turn,
    window_messages,
)
from app.agents.kernel.runtime import (
    pending_interrupt,
    resume_assistant_stream,
    stream_assistant,
)
from app.agents.memory.recall import reflect_memories, should_reflect, summarize_session
from app.modules.assistant.memory_ops import (
    apply_memory_operation,
    decide_memory_write,
    hidden_body_memory,
    memory_center_payload,
    profile_with_live_avoids,
)
from app.agents.observability.events import iter_with_debug
from app.common.exceptions import AppException
from app.core.config import get_settings
from app.common.sse import delta_event, done_event, interrupt_event, result_event, step_event
from app.infra.tables import AssistantMessage, AssistantSession
from app.modules.assistant.hitl import enrich_interrupt, plan_draft
from app.modules.assistant.repository import AssistantRepository
from app.tools.assistant import build_assistant_tools
from app.tools.draft import last_plan_draft
from app.modules.profile.service import ProfileService


def _not_found() -> AppException:
    # 会话不存在或不属于当前用户时统一用 404，不泄露他人会话是否存在
    return AppException("会话不存在", code=40400, status_code=404)


def _pending_block() -> AppException:
    # 存在未决确认卡时阻断新消息，避免图状态与账本错位
    return AppException("请先确认或取消当前修改", code=40900, status_code=409)


class AssistantService:
    """一次请求一个实例：测试与 CRUD 传 Session，流式生产传 session_scope。"""

    def __init__(self, session_or_provider: SessionProvider, checkpointer: Any = None) -> None:
        self.provider = session_or_provider
        self.checkpointer = checkpointer
        # CRUD / 测试仍绑定调用方 Session；流式入口传 provider 时按阶段开短会话
        if isinstance(session_or_provider, Session):
            self.session = session_or_provider
            self.repo = AssistantRepository(session_or_provider)
        else:
            self.session = None
            self.repo = None

    def create_session(self, user_id: int, title: str | None = None) -> dict[str, Any]:
        # 会话 id 用 uuid4 字符串，同时作为账本主键与 checkpoint 的后缀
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
                # 引用来源以 JSON 数组存库，解析失败时降级为空数组不影响历史展示
                try:
                    item["sources"] = json.loads(msg.sources_json or "[]")
                except json.JSONDecodeError:
                    item["sources"] = []
            messages.append(item)
        return {"session_id": row.id, "title": row.title, "messages": messages}

    async def get_pending(self, user_id: int, session_id: str) -> dict[str, Any] | None:
        with open_session(self.provider) as session:
            row = AssistantRepository(session).get_owned(user_id, session_id)
            if row is None:
                raise _not_found()
            sid = row.id
        # checkpointer 等待期间不持有 Session；工具与确认卡各自开短会话
        pending = await pending_interrupt(
            user_id=user_id,
            session_id=sid,
            tools=build_assistant_tools(self.provider, user_id),
            checkpointer=self.checkpointer,
            thread_id=checkpoint_thread_id(user_id, sid),
        )
        return enrich_interrupt(self.provider, user_id, pending)

    async def _ensure_no_pending(self, user_id: int, session_id: str) -> None:
        # 发新消息前先守卫：有未确认写操作时拒绝，防止丢掉待确认的修改
        pending = await self.get_pending(user_id, session_id)
        if pending:
            raise _pending_block()

    async def delete_session(self, user_id: int, session_id: str) -> None:
        row = self.repo.get_owned(user_id, session_id)
        if row is None:
            raise _not_found()
        self.repo.soft_delete_session(row)
        # 同步清掉会话缓存、记忆冻结快照和 checkpointer 里的图状态/未决 interrupt
        clear_session(user_id, session_id)
        clear_memory_snapshot(user_id, session_id)
        if self.checkpointer is not None:
            await self.checkpointer.adelete_thread(checkpoint_thread_id(user_id, session_id))

    def _begin_turn(
        self,
        user_id: int,
        message: str,
        session_id: str | None,
    ) -> dict[str, Any]:
        """准备一轮对话：短会话读上下文 → 关闭后改写 → 短事务提交用户问题。"""
        with open_session(self.provider) as session:
            repo = AssistantRepository(session)
            row = self._ensure_session_row(repo, user_id, session_id)
            sid = row.id
            thread_id = checkpoint_thread_id(user_id, sid)
            history_rows = repo.list_messages(user_id, sid)
            history = [{"id": m.id, "role": m.role, "content": m.content} for m in history_rows]
            cached = load_session(user_id, sid)
            window_src = history or cached["messages"]
            profile = profile_with_live_avoids(session, user_id, ProfileService(session).get_profile(user_id))
            previous_workflow = row.previous_workflow or ""
            active_workflow = row.active_workflow or ""
            summary = row.summary if needs_summary(len(history)) or bool(row.summary) else ""
            memory_text = self._memory_text_for_turn(
                user_id, message, active_workflow or previous_workflow, repo=repo
            )
            session.commit()

        window = window_messages(window_src)
        # 中断后续跑：账本里可能已有本轮用户问题，避免窗口里再拼一遍
        if window and window[-1].get("role") == "user" and window[-1].get("content") == message:
            window = window[:-1]
        packed = pack_model_messages(
            window=window,
            user_text=message,
            safety_text=profile_safety_text(profile),
            summary=summary,
            preference_text=profile_preference_text(profile),
            memory_text=memory_text,
        )
        from app.agents.safety.guard import blocked_user_text

        # 落库前先做输入守卫，拦截越权医疗/危险请求
        blocked = blocked_user_text(message)
        if blocked:
            raise AppException(blocked, code=40000, status_code=400)

        # 重放或中断恢复时同一条用户问题可能已在账本，避免重复落库
        last = history[-1] if history else None
        already_asked = bool(last and last["role"] == "user" and last["content"] == message)
        with open_session(self.provider) as session:
            repo = AssistantRepository(session)
            if repo.get_owned(user_id, sid) is None:
                raise _not_found()
            if not already_asked:
                repo.add_message(
                    AssistantMessage(
                        session_id=sid,
                        user_id=user_id,
                        role="user",
                        content=message,
                        created_by=user_id,
                        updated_by=user_id,
                    )
                )
            # 进入图执行前用户消息必须已提交，确认卡/断连路径都不能回滚
            session.commit()
        return {
            "session_id": sid,
            "thread_id": thread_id,
            "tools": build_assistant_tools(self.provider, user_id),
            "packed": packed,
            "cached": cached,
            "profile": profile,
            "previous_workflow": previous_workflow,
            "active_workflow": active_workflow,
        }

    def _memory_text_for_turn(
        self,
        user_id: int,
        user_text: str,
        workflow: str,
        repo: AssistantRepository | None = None,
    ) -> str:
        """每轮按任务挑选已生效记忆；候选不注入，修改后当前会话下一轮立即可见。"""
        if not bool(getattr(get_settings(), "memory_enabled", True)):
            return ""
        rows = [
            row
            for row in (repo or self.repo).list_memories(user_id, limit=200)
            if not hidden_body_memory(row.content)
        ]
        return memories_text(select_memories_for_turn(rows, user_text, workflow))

    def _finish_turn(
        self,
        *,
        user_id: int,
        message: str,
        ctx: dict[str, Any],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """落库助手回答、用首条消息命名会话、记录工作流状态并刷新会话缓存。"""
        session_id = str(ctx["session_id"])
        answer = str(result.get("answer") or "")
        sources = list(result.get("sources") or [])
        active = str(result.get("active_workflow") or "")
        previous = ""
        all_msgs: list[dict[str, Any]] = []

        with open_session(self.provider) as session:
            repo = AssistantRepository(session)
            # 短会话关闭后 ORM 行已脱离，必须按 session_id 重新加载
            row = repo.get_owned(user_id, session_id)
            if row is None:
                return {
                    "answer": answer,
                    "intent": result.get("intent") or active or "guide",
                    "active_workflow": active,
                    "sources": sources,
                    "meta": result.get("meta") or {},
                    "session_id": session_id,
                    "session_missing": True,
                }
            previous = str(row.active_workflow or "")
            repo.add_message(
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
            # 默认标题「新对话」用用户首句前 20 字自动命名
            if row.title == "新对话" and message:
                row.title = message[:20]
            # 把上一轮 active 挪到 previous，供下一轮判断写流程是否延续
            row.active_workflow = active
            row.previous_workflow = previous
            row.updated_by = user_id
            session.flush()
            all_msgs = [
                {"id": m.id, "role": m.role, "content": m.content}
                for m in repo.list_messages(user_id, row.id)
            ]
            from app.infra.outbox import enqueue_after_turn

            enqueue_after_turn(
                session,
                user_id=user_id,
                session_id=row.id,
                message=message,
                answer=answer,
                intent=str(result.get("intent") or active or "guide"),
            )
            session.commit()

        save_session(
            user_id,
            session_id,
            messages=window_messages(all_msgs),
            active_workflow=active,
            previous_workflow=previous,
        )

        return {
            "answer": answer,
            "intent": result.get("intent") or active or "guide",
            "active_workflow": active,
            "sources": sources,
            "meta": result.get("meta") or {},
            "session_id": session_id,
            "memory_notices": pop_memory_notices(user_id, session_id),
        }

    async def chat_stream(
        self,
        user_id: int,
        message: str,
        session_id: str | None = None,
        debug: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        """SSE 流式对话入口：逐段吐 delta，落库后发 result 与 done。"""
        if session_id:
            await self._ensure_no_pending(user_id, session_id)
        ctx = self._begin_turn(user_id, message, session_id)
        sid = ctx["session_id"]
        cached = ctx["cached"]
        result: dict[str, Any] = {}
        interrupted = False
        async for kind, data in iter_with_debug(
            stream_assistant(
                user_id=user_id,
                session_id=sid,
                packed_messages=ctx["packed"],
                tools=ctx["tools"],
                previous_workflow=ctx["previous_workflow"] or cached.get("previous_workflow") or "",
                active_workflow=ctx["active_workflow"] or cached.get("active_workflow") or "",
                checkpointer=self.checkpointer,
                thread_id=ctx["thread_id"],
            ),
            debug,
        ):
            if kind == "step":
                yield step_event({**(data or {})})
            elif kind == "delta":
                yield delta_event(str(data))
            elif kind == "interrupt":
                interrupted = True
                yield interrupt_event({**(enrich_interrupt(self.provider, user_id, data or {}) or {}), "session_id": sid})
            elif kind == "result":
                result = data
        if interrupted:
            # 被确认卡打断时只发 done 收尾，不产 result 事件
            yield done_event()
            return
        payload = self._finish_turn(user_id=user_id, message=message, ctx=ctx, result=result)
        yield result_event(payload)
        yield done_event()
        if not payload.get("session_missing"):
            self._schedule_after_turn(
                user_id, sid, message, str(payload.get("answer") or ""), str(payload.get("intent") or "")
            )

    def _last_user_text(self, user_id: int, session_id: str) -> str:
        # resume 没有新用户消息，从账本取最后一条用户原话供摘要与记忆反思使用
        with open_session(self.provider) as session:
            rows = AssistantRepository(session).list_messages(user_id, session_id)
            for msg in reversed(rows):
                if msg.role == "user":
                    return msg.content
        return ""

    async def resume_stream(
        self,
        user_id: int,
        session_id: str,
        decisions: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        """SSE 流式恢复写操作，事件结构与 chat_stream 一致。"""
        with open_session(self.provider) as session:
            row = AssistantRepository(session).get_owned(user_id, session_id)
            if row is None:
                raise _not_found()
            sid = row.id
            previous_workflow = row.previous_workflow or ""
        pending = await self.get_pending(user_id, sid)
        if not pending:
            raise AppException("当前没有待确认的修改", code=40000, status_code=400)
        result: dict[str, Any] = {}
        interrupted = False
        async for kind, data in resume_assistant_stream(
            user_id=user_id,
            session_id=sid,
            decisions=self._normalize_decisions(user_id, decisions, pending),
            tools=build_assistant_tools(self.provider, user_id),
            previous_workflow=previous_workflow,
            checkpointer=self.checkpointer,
            thread_id=checkpoint_thread_id(user_id, sid),
        ):
            if kind == "delta":
                yield delta_event(str(data))
            elif kind == "interrupt":
                interrupted = True
                yield interrupt_event({**(enrich_interrupt(self.provider, user_id, data or {}) or {}), "session_id": sid})
            elif kind == "result":
                result = data
        if interrupted:
            yield done_event()
            return
        last_user = self._last_user_text(user_id, sid)
        ctx = {"session_id": sid}
        payload = self._finish_turn(
            user_id=user_id,
            message=last_user,
            ctx=ctx,
            result=result,
        )
        yield result_event(payload)
        yield done_event()
        if not payload.get("session_missing"):
            self._schedule_after_turn(
                user_id,
                sid,
                last_user,
                str(payload.get("answer") or ""),
                str(payload.get("intent") or ""),
            )

    def _normalize_decisions(
        self, user_id: int, decisions: list[dict[str, Any]], pending: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """校验前端确认决策并转成 LangGraph Command 期望的 decisions 结构。"""
        requests = list(pending.get("action_requests") or [])
        if requests and len(decisions) != len(requests):
            # 决策数量必须与确认项一一对应，防止错位应用
            raise AppException("确认项数量不匹配", code=40000, status_code=400)
        out: list[dict[str, Any]] = []
        for item in decisions:
            kind = str(item.get("type") or "")
            if kind not in {"approve", "edit", "reject"}:
                raise AppException("只支持确认、修改或取消", code=40000, status_code=400)
            # 按位置对齐 pending 中的请求，用于校验 edit 的工具名
            req = requests[len(out)] if len(out) < len(requests) else {}
            row: dict[str, Any] = {"type": kind}
            if kind == "reject" and item.get("message"):
                row["message"] = str(item.get("message"))
            if kind == "edit":
                edited = item.get("edited_action") or {}
                name = str(edited.get("name") or "")
                args = edited.get("args")
                expected = str(req.get("name") or "")
                # 编辑必须带合法 args，且不允许借机改成另一个工具
                if not name or not isinstance(args, dict) or (expected and name != expected):
                    raise AppException("修改内容无效", code=40000, status_code=400)
                row["edited_action"] = {"name": name, "args": args}
            if str(req.get("name") or "") == "save_meal_plan" and kind in {"approve", "edit"}:
                # 方案卡内容大，确认时以缓存草稿为准，缺失时再回退到编辑参数
                args = (row.get("edited_action") or {}).get("args") or dict(req.get("args") or {})
                draft = plan_draft(args.get("draft"))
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

    def _discard_conflict_memories(self, user_id: int, profile: dict[str, Any]) -> None:
        # 档案是过敏/忌口的权威来源，与档案冲突的旧记忆作废，避免再次注入上下文
        for row in self.repo.list_memories(user_id, limit=50):
            if memory_conflicts_profile(row.content or "", profile):
                self.repo.discard_memory(row)

    def _ensure_session(self, user_id: int, session_id: str | None) -> AssistantSession:
        return self._ensure_session_row(self.repo, user_id, session_id)

    def _ensure_session_row(
        self, repo: AssistantRepository, user_id: int, session_id: str | None
    ) -> AssistantSession:
        sid = (session_id or "").strip()
        if not sid:
            # 未指定会话时新建，立即回查得到 ORM 行对象
            row = AssistantSession(
                id=str(uuid4()),
                user_id=user_id,
                title="新对话",
                created_by=user_id,
                updated_by=user_id,
            )
            repo.create_session(row)
            return row
        row = repo.get_owned(user_id, sid)
        if row is None:
            raise _not_found()
        return row

    def _schedule_after_turn(
        self, user_id: int, session_id: str, message: str, answer: str, intent: str = ""
    ) -> None:
        from app.infra.outbox import relay_running, wake_relay

        if relay_running():
            wake_relay()
            return
        # shortcut: 测试或未启动 lifespan 时仍本地执行 after_turn，Relay 启动后走 Outbox
        asyncio.create_task(
            asyncio.to_thread(run_after_turn, user_id, session_id, message, answer, intent)
        )

    def _maybe_summarize(self, row: AssistantSession, messages: list[dict[str, Any]]) -> None:
        # 只压缩最近 24 条窗口之外的旧消息，用 summarized_until_id 做增量游标避免重复摘要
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
    ) -> list[dict[str, Any]]:
        """把反思模型产出的 add/replace/remove 操作应用到有界记忆集合；返回执行结果。"""
        rows = self.repo.list_memories(user_id, limit=200)
        ops = reflect_memories(
            user_text=user_text, assistant_text=assistant_text, profile=profile, memories=rows
        )
        # 兼容旧式候选 [{kind, content}]：当作 add 处理。
        normalized: list[dict[str, Any]] = []
        for item in ops or []:
            if not isinstance(item, dict):
                continue
            if not item.get("action") and item.get("content"):
                normalized.append({**item, "action": "add"})
            else:
                normalized.append(item)
        results: list[dict[str, Any]] = []
        rows = self.repo.list_memories(user_id, limit=200)
        for op in normalized:
            decision = decide_memory_write(
                op=op, user_text=user_text, source="reflect", rows=rows
            )
            if decision["route"] == "profile":
                results.append({"ok": False, "message": "身体指标不写入普通记忆"})
                continue
            if decision["route"] == "confirm":
                # 过敏和健康限制不能靠后台反思落库，等用户在对话或记忆中心确认。
                results.append({"ok": False, "message": "过敏和健康限制需用户确认"})
                continue
            if str(op.get("action") or "") != "add":
                # shortcut: 推断出的改写/删除不直接动已生效记忆，避免后台反思改掉用户确认过的事实
                results.append({"ok": False, "message": "推断出的修改先不落库"})
                continue
            result = apply_memory_operation(
                self.repo,
                user_id=user_id,
                profile=profile,
                op={**op, "kind": op.get("kind") or decision["kind"], "target": op.get("target") or decision["target"]},
                source_session_id=session_id,
                status="candidate",
                source="inferred",
                sensitivity=decision["sensitivity"],
            )
            results.append(result)
        for result in results:
            if not result.get("ok"):
                from app.core.logging import get_logger

                get_logger("assistant.recall").info(
                    "长期记忆操作未生效：%s", result.get("message") or result.get("error")
                )
        return results

    def list_memory_entries(self, user_id: int) -> dict[str, Any]:
        """记忆中心：分组条目 + 档案身体指标。"""
        profile = ProfileService(self.session).get_profile(user_id)
        data = memory_center_payload(self.repo, user_id, profile)
        data["body"] = {
            "height_cm": profile.get("height_cm"),
            "weight_kg": profile.get("weight_kg"),
            "activity_level": profile.get("activity_level"),
            "goal": profile.get("goal"),
            "updated_at": profile.get("updated_at") or "",
        }
        return data

    def add_memory_entry(
        self,
        user_id: int,
        *,
        target: str = "",
        kind: str = "",
        content: str,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """记忆中心一句话添加：自动分类；过敏和健康限制未确认时不落库。"""
        profile = ProfileService(self.session).get_profile(user_id)
        op = {"action": "add", "target": target, "kind": kind, "content": content}
        decision = decide_memory_write(
            op=op,
            user_text=content,
            source="manual",
            rows=self.repo.list_memories(user_id, limit=200),
            confirmed=confirmed,
        )
        if decision["route"] == "profile":
            raise AppException("身高、体重、目标和活动量请在健康档案里修改", code=40000, status_code=400)
        if decision["route"] == "confirm" and not confirmed:
            data = self.list_memory_entries(user_id)
            data["needs_confirm"] = True
            data["pending"] = {
                "content": content,
                "kind": decision["kind"],
                "sensitivity": decision["sensitivity"],
                "message": "这条涉及过敏或健康限制，确认后才会记住。",
            }
            return data
        if decision["sensitivity"] == "safety" and "过敏" in content:
            name = content.replace("对", "").replace("过敏", "").strip(" ：:，,。")
            if not name:
                raise AppException("没有识别出过敏原", code=40000, status_code=400)
            ProfileService(self.session).patch_profile(user_id, {"allergens_add": [name]})
            return self.list_memory_entries(user_id)
        result = apply_memory_operation(
            self.repo,
            user_id=user_id,
            profile=profile,
            op={"action": "add", "target": target or decision["target"], "kind": kind or decision["kind"], "content": content},
            source="manual",
            sensitivity=decision["sensitivity"],
        )
        if not result.get("ok"):
            raise AppException(str(result.get("message") or "记忆写入失败"), code=40000, status_code=400)
        return self.list_memory_entries(user_id)

    def adopt_memory_entry(self, user_id: int, memory_id: int) -> dict[str, Any]:
        row = self.repo.get_memory_by_id(user_id, memory_id)
        if row is None or str(row.status or "") != "candidate":
            raise AppException("待确认记忆不存在", code=40400, status_code=404)
        content = str(row.content or "")
        if "过敏" in content:
            name = content.replace("对", "").replace("过敏", "").strip(" ：:，,。")
            if not name:
                raise AppException("没有识别出过敏原", code=40000, status_code=400)
            ProfileService(self.session).patch_profile(user_id, {"allergens_add": [name]})
            self.repo.discard_memory(row)
            return self.list_memory_entries(user_id)
        adopted, err = self.repo.adopt_memory(row)
        if adopted is None:
            raise AppException(str((err or {}).get("message") or "采用失败"), code=40000, status_code=400)
        return self.list_memory_entries(user_id)

    def observe_memory_entry(self, user_id: int, memory_id: int) -> dict[str, Any]:
        row = self.repo.get_memory_by_id(user_id, memory_id)
        if row is None or str(row.status or "") != "candidate":
            raise AppException("待确认记忆不存在", code=40400, status_code=404)
        return self.list_memory_entries(user_id)

    def update_memory_entry(
        self, user_id: int, memory_id: int, *, target: str = "", kind: str = "", content: str
    ) -> dict[str, Any]:
        """管理接口编辑记忆条目（按 id）；未传 target/kind 时保留旧值。"""
        row = self.repo.get_memory_by_id(user_id, memory_id)
        if row is None:
            raise AppException("记忆条目不存在", code=40400, status_code=404)
        profile = ProfileService(self.session).get_profile(user_id)
        from app.agents.memory.memory import validate_memory_candidate

        norm_target, norm_kind, text, err = validate_memory_candidate(
            kind or str(row.kind or "other"),
            content,
            profile=profile,
            target=target or str(row.target or ""),
        )
        if err:
            raise AppException(err, code=40000, status_code=400)
        updated, repo_err = self.repo.update_memory_by_id(
            user_id=user_id,
            memory_id=memory_id,
            content=text,
            kind=norm_kind,
            target=norm_target,
        )
        if updated is None:
            raise AppException(
                str((repo_err or {}).get("message") or "记忆更新失败"), code=40000, status_code=400
            )
        return self.list_memory_entries(user_id)

    def delete_memory_entry(self, user_id: int, memory_id: int) -> dict[str, Any]:
        """管理接口删除记忆条目（软删作废）。"""
        row = self.repo.get_memory_by_id(user_id, memory_id)
        if row is None:
            raise AppException("记忆条目不存在", code=40400, status_code=404)
        self.repo.discard_memory(row)
        return self.list_memory_entries(user_id)

    @staticmethod
    def _session_out(row: AssistantSession) -> dict[str, Any]:
        # 列表/创建接口的会话摘要输出，不暴露内部列
        return {
            "session_id": row.id,
            "title": row.title,
            "updated_at": row.updated_at.isoformat() if row.updated_at else "",
        }


def run_after_turn(
    user_id: int,
    session_id: str,
    message: str,
    answer: str,
    intent: str = "",
    *,
    raise_errors: bool = False,
) -> None:
    """回答已经发给用户后，再做摘要和长期记忆。失败只影响记忆，不回滚本轮回答。"""
    try:
        with session_scope() as session:
            svc = AssistantService(session)
            row = svc.repo.get_owned(user_id, session_id)
            if row is None:
                # 会话可能已被用户删除，直接放弃后台任务
                return
            messages = [
                {"id": m.id, "role": m.role, "content": m.content}
                for m in svc.repo.list_messages(user_id, session_id)
            ]
            svc._maybe_summarize(row, messages)
            profile = ProfileService(session).get_profile(user_id)
            # 先按最新档案清理冲突记忆，再按「信号词+每 N 轮兜底」闸门决定是否反思写入
            svc._discard_conflict_memories(user_id, profile)
            if should_reflect(message=message, answer=answer, intent=intent, messages=messages):
                svc._maybe_remember(user_id, session_id, message, answer, profile)
    except Exception:
        from app.core.logging import get_logger

        get_logger("assistant").exception("回合后记忆处理失败")
        if raise_errors:
            raise
