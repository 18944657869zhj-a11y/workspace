"""助手会话/消息/长期记忆的数据访问。

所有查询都带 user_id 做归属隔离，删除统一走软删（is_deleted + deleted_at）；
长期记忆为有界双通道条目（user/memory），按唯一子串 replace/remove 整理；冲突档案记忆用 status=discarded 作废。
"""

from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.memory.memory import memory_char_limit, memory_usage_breakdown, target_for_kind
from app.infra.tables import AssistantMessage, AssistantSession, UserMemory


class AssistantRepository:
    """封装 AssistantSession / AssistantMessage / UserMemory 三张表的读写。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_session(self, row: AssistantSession) -> AssistantSession:
        # flush 而非 commit：事务边界由上层 session_scope 统一控制，这里只为拿回自增/时间戳
        self.session.add(row)
        self.session.flush()
        return row

    def get_owned(self, user_id: int, session_id: str) -> AssistantSession | None:
        # 同时限定 user_id 与 is_deleted，避免越权访问或读到已删会话
        return self.session.scalar(
            select(AssistantSession).where(
                AssistantSession.id == session_id,
                AssistantSession.user_id == user_id,
                AssistantSession.is_deleted.is_(False),
            )
        )

    def list_sessions(self, user_id: int) -> list[AssistantSession]:
        # 最近更新的会话排前，并列时按创建时间倒序
        return list(
            self.session.scalars(
                select(AssistantSession)
                .where(AssistantSession.user_id == user_id, AssistantSession.is_deleted.is_(False))
                .order_by(AssistantSession.updated_at.desc(), AssistantSession.created_at.desc())
            ).all()
        )

    def list_messages(self, user_id: int, session_id: str) -> list[AssistantMessage]:
        # 按自增 id 升序返回，保证对话历史顺序与摘要游标（summarized_until_id）可比
        return list(
            self.session.scalars(
                select(AssistantMessage)
                .where(
                    AssistantMessage.user_id == user_id,
                    AssistantMessage.session_id == session_id,
                    AssistantMessage.is_deleted.is_(False),
                )
                .order_by(AssistantMessage.id)
            ).all()
        )

    def add_message(self, row: AssistantMessage) -> AssistantMessage:
        self.session.add(row)
        self.session.flush()
        return row

    def soft_delete_session(self, row: AssistantSession) -> None:
        # 会话与消息用同一时间戳软删，保留审计痕迹
        now = datetime.now()
        row.is_deleted = True
        row.deleted_at = now
        for msg in self.list_messages(row.user_id, row.id):
            msg.is_deleted = True
            msg.deleted_at = now
        self.session.flush()

    def list_memories(self, user_id: int, limit: int = 50) -> list[UserMemory]:
        """只取 active 记忆条目，按更新时间倒序；上限仅作异常数据兜底，容量由字符上限约束。"""
        return self.list_memory_rows(user_id, statuses=("active",), limit=limit)

    def list_memory_rows(
        self, user_id: int, *, statuses: tuple[str, ...] = ("active",), limit: int = 50
    ) -> list[UserMemory]:
        return list(
            self.session.scalars(
                select(UserMemory)
                .where(
                    UserMemory.user_id == user_id,
                    UserMemory.is_deleted.is_(False),
                    UserMemory.status.in_(statuses),
                )
                .order_by(UserMemory.updated_at.desc(), UserMemory.id.desc())
                .limit(limit)
            ).all()
        )

    @staticmethod
    def _memory_dict(row: UserMemory) -> dict[str, object]:
        return {
            "id": int(row.id),
            "target": str(row.target or target_for_kind(row.kind)),
            "kind": str(row.kind or "other"),
            "content": str(row.content or ""),
            "status": str(row.status or "active"),
            "source": str(getattr(row, "source", "") or "explicit"),
            "sensitivity": str(getattr(row, "sensitivity", "") or "preference"),
        }

    @staticmethod
    def _norm_content(text: str) -> str:
        return re.sub(r"\s+", " ", str(text or "")).strip().casefold()

    def memory_usage(self, user_id: int) -> dict[str, dict[str, int]]:
        return memory_usage_breakdown(self.list_memories(user_id, limit=200))

    def _duplicate_of(
        self, rows: list[UserMemory], target: str, content: str, *, exclude_id: int | None = None
    ) -> UserMemory | None:
        norm = self._norm_content(content)
        for row in rows:
            if exclude_id is not None and int(row.id) == exclude_id:
                continue
            if str(row.target or target_for_kind(row.kind)) == target and self._norm_content(row.content) == norm:
                return row
        return None

    def _full_error(self, rows: list[UserMemory], target: str, used: int, limit: int) -> dict:
        usage = memory_usage_breakdown(rows)
        entries = [self._memory_dict(row) for row in rows if str(row.target or target_for_kind(row.kind)) == target]
        return {
            "error": "memory_full",
            "message": (
                f"{target} 记忆已达 {used}/{limit} 字符上限，请先用 replace 合并或 remove 淘汰旧条目后再 add。"
            ),
            "target": target,
            "current_entries": entries,
            "usage": usage,
        }

    def add_memory(
        self,
        *,
        user_id: int,
        target: str,
        kind: str,
        content: str,
        source_session_id: str = "",
        status: str = "active",
        source: str = "explicit",
        sensitivity: str = "preference",
    ) -> tuple[UserMemory | None, dict | None]:
        """有界 add：重复拒绝；超出目标通道字符上限返回 memory_full（含当前条目与使用率）。"""
        # 候选不占生效容量，但要和已生效、待确认条目一起查重，避免同一句话存两份。
        known = self.list_memory_rows(user_id, statuses=("active", "candidate"), limit=200)
        rows = [row for row in known if str(row.status or "") == "active"]
        duplicate = self._duplicate_of(known, target, content)
        if duplicate is not None:
            # 用户后来明确确认时，把先前推断出的候选收成生效记忆。
            if status == "active" and str(duplicate.status or "") == "candidate":
                adopted, err = self.adopt_memory(duplicate)
                if adopted is not None:
                    # 用户后来明确说出时，候选改记为明确来源，记忆中心才能显示「你明确告诉我的」。
                    if source in {"explicit", "manual"}:
                        adopted.source = source
                    if sensitivity in {"preference", "safety", "health"}:
                        adopted.sensitivity = sensitivity
                    self.session.flush()
                return adopted, err
            return None, {"error": "duplicate", "message": "未添加重复项", "usage": memory_usage_breakdown(rows)}
        if status == "active":
            limit = memory_char_limit(target)
            used = sum(
                len(str(row.content or ""))
                for row in rows
                if str(row.target or target_for_kind(row.kind)) == target
            )
            if used + len(content) > limit:
                return None, self._full_error(rows, target, used, limit)
        row = UserMemory(
            user_id=user_id,
            target=target,
            kind=kind,
            content=content,
            source_session_id=source_session_id,
            status=status if status in {"active", "candidate"} else "active",
            source=source if source in {"explicit", "inferred", "manual"} else "explicit",
            sensitivity=sensitivity if sensitivity in {"preference", "safety", "health"} else "preference",
        )
        self.session.add(row)
        self.session.flush()
        return row, None

    def _match_memory(
        self, rows: list[UserMemory], old_text: str, target: str = ""
    ) -> tuple[UserMemory | None, dict | None]:
        needle = re.sub(r"\s+", " ", str(old_text or "")).strip()
        if not needle:
            return None, {"error": "old_text_required", "message": "replace/remove 需要提供 old_text 定位旧条目"}
        candidates = [
            row
            for row in rows
            if (not target or str(row.target or target_for_kind(row.kind)) == target)
            and needle in re.sub(r"\s+", " ", str(row.content or ""))
        ]
        if not candidates:
            return None, {"error": "not_found", "message": f"没有找到匹配的记忆条目：{needle}"}
        if len(candidates) > 1:
            return None, {
                "error": "ambiguous",
                "message": "old_text 匹配到多条记忆，请提供更精确的唯一片段",
                "matches": [self._memory_dict(row) for row in candidates],
            }
        return candidates[0], None

    def replace_memory(
        self,
        *,
        user_id: int,
        old_text: str,
        content: str,
        target: str = "",
        kind: str = "",
        source_session_id: str = "",
    ) -> tuple[UserMemory | None, dict | None]:
        """replace：old_text 唯一匹配旧条目后替换内容，校验重复与目标通道容量。"""
        rows = self.list_memories(user_id, limit=200)
        row, err = self._match_memory(rows, old_text, target)
        if err is not None or row is None:
            return None, err
        old_target = str(row.target or target_for_kind(row.kind))
        new_kind = str(kind or "").strip().lower() or str(row.kind or "other")
        new_target = str(target or "").strip().lower() or (
            target_for_kind(new_kind) if kind else old_target
        )
        if self._duplicate_of(rows, new_target, content, exclude_id=int(row.id)) is not None:
            return None, {"error": "duplicate", "message": "未添加重复项", "usage": memory_usage_breakdown(rows)}
        limit = memory_char_limit(new_target)
        used_new = sum(
            len(str(item.content or ""))
            for item in rows
            if int(item.id) != int(row.id)
            and str(item.target or target_for_kind(item.kind)) == new_target
        )
        if used_new + len(content) > limit:
            return None, self._full_error(rows, new_target, used_new, limit)
        row.target = new_target
        row.kind = new_kind
        row.content = content
        if source_session_id:
            row.source_session_id = source_session_id
        self.session.flush()
        return row, None

    def remove_memory(
        self, *, user_id: int, old_text: str, target: str = ""
    ) -> tuple[UserMemory | None, dict | None]:
        """remove：old_text 唯一匹配后软删作废。"""
        rows = self.list_memories(user_id, limit=200)
        row, err = self._match_memory(rows, old_text, target)
        if err is not None or row is None:
            return None, err
        self.discard_memory(row)
        return row, None

    def get_memory_by_id(self, user_id: int, memory_id: int) -> UserMemory | None:
        return self.session.scalar(
            select(UserMemory).where(
                UserMemory.id == memory_id,
                UserMemory.user_id == user_id,
                UserMemory.is_deleted.is_(False),
                UserMemory.status.in_(("active", "candidate")),
            )
        )

    def adopt_memory(self, row: UserMemory) -> tuple[UserMemory | None, dict | None]:
        """把候选收成生效记忆；容量不够时保持候选，不静默丢掉。"""
        if str(row.status or "") != "candidate":
            return row, None
        rows = self.list_memories(int(row.user_id), limit=200)
        target = str(row.target or target_for_kind(row.kind))
        if self._duplicate_of(rows, target, str(row.content or "")) is not None:
            return None, {"error": "duplicate", "message": "未添加重复项", "usage": memory_usage_breakdown(rows)}
        limit = memory_char_limit(target)
        used = sum(
            len(str(item.content or ""))
            for item in rows
            if str(item.target or target_for_kind(item.kind)) == target
        )
        if used + len(str(row.content or "")) > limit:
            return None, self._full_error(rows, target, used, limit)
        row.status = "active"
        self.session.flush()
        return row, None

    def update_memory_by_id(
        self,
        *,
        user_id: int,
        memory_id: int,
        content: str,
        kind: str,
        target: str,
    ) -> tuple[UserMemory | None, dict | None]:
        """管理页按 id 编辑条目；复用有界/重复校验。"""
        row = self.get_memory_by_id(user_id, memory_id)
        if row is None:
            return None, {"error": "not_found", "message": "记忆条目不存在"}
        rows = self.list_memories(user_id, limit=200)
        if self._duplicate_of(rows, target, content, exclude_id=int(row.id)) is not None:
            return None, {"error": "duplicate", "message": "未添加重复项", "usage": memory_usage_breakdown(rows)}
        limit = memory_char_limit(target)
        used_new = sum(
            len(str(item.content or ""))
            for item in rows
            if int(item.id) != int(row.id)
            and str(item.target or target_for_kind(item.kind)) == target
        )
        if used_new + len(content) > limit:
            return None, self._full_error(rows, target, used_new, limit)
        row.content = content
        row.kind = kind
        row.target = target
        self.session.flush()
        return row, None

    def discard_memory(self, row: UserMemory) -> None:
        # 作废旧记忆：标 discarded + 软删，而不是物理删行
        row.status = "discarded"
        row.is_deleted = True
        row.deleted_at = datetime.now()
        self.session.flush()
