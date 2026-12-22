"""助手会话/消息/长期记忆的数据访问。

所有查询都带 user_id 做归属隔离，删除统一走软删（is_deleted + deleted_at）；
长期记忆按 (user_id, kind) 唯一，冲突档案的候选记忆通过 status=discarded 作废而非物理删除。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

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

    def list_memories(self, user_id: int, limit: int = 12) -> list[UserMemory]:
        # 只取 active 记忆注入系统上下文，按更新时间倒序并限制条数防止上下文膨胀
        return list(
            self.session.scalars(
                select(UserMemory)
                .where(
                    UserMemory.user_id == user_id,
                    UserMemory.is_deleted.is_(False),
                    UserMemory.status == "active",
                )
                .order_by(UserMemory.updated_at.desc())
                .limit(limit)
            ).all()
        )

    def get_memory(self, user_id: int, kind: str) -> UserMemory | None:
        # 不区分 status，便于 upsert 时复活此前被 discarded 的同类型记忆
        return self.session.scalar(
            select(UserMemory).where(
                UserMemory.user_id == user_id,
                UserMemory.kind == kind,
            )
        )

    def upsert_memory(
        self,
        *,
        user_id: int,
        kind: str,
        content: str,
        source_session_id: str,
    ) -> UserMemory:
        """按 (user_id, kind) 覆盖写入一条稳定记忆；已废弃行会被重新激活。"""
        row = self.get_memory(user_id, kind)
        if row is None:
            row = UserMemory(
                user_id=user_id,
                kind=kind,
                content=content,
                source_session_id=source_session_id,
                status="active",
            )
            self.session.add(row)
        else:
            row.content = content
            row.source_session_id = source_session_id
            row.status = "active"
            row.is_deleted = False
            row.deleted_at = None
        self.session.flush()
        return row

    def discard_memory(self, row: UserMemory) -> None:
        # 档案变更后作废旧记忆：标 discarded + 软删，而不是物理删行
        row.status = "discarded"
        row.is_deleted = True
        row.deleted_at = datetime.now()
        self.session.flush()
