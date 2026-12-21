"""助手会话/消息/长期记忆的数据访问。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infra.tables import AssistantMessage, AssistantSession, UserMemory


class AssistantRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_session(self, row: AssistantSession) -> AssistantSession:
        self.session.add(row)
        self.session.flush()
        return row

    def get_owned(self, user_id: int, session_id: str) -> AssistantSession | None:
        return self.session.scalar(
            select(AssistantSession).where(
                AssistantSession.id == session_id,
                AssistantSession.user_id == user_id,
                AssistantSession.is_deleted.is_(False),
            )
        )

    def list_sessions(self, user_id: int) -> list[AssistantSession]:
        return list(
            self.session.scalars(
                select(AssistantSession)
                .where(AssistantSession.user_id == user_id, AssistantSession.is_deleted.is_(False))
                .order_by(AssistantSession.updated_at.desc(), AssistantSession.created_at.desc())
            ).all()
        )

    def list_messages(self, user_id: int, session_id: str) -> list[AssistantMessage]:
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
        now = datetime.now()
        row.is_deleted = True
        row.deleted_at = now
        for msg in self.list_messages(row.user_id, row.id):
            msg.is_deleted = True
            msg.deleted_at = now
        self.session.flush()

    def list_memories(self, user_id: int, limit: int = 12) -> list[UserMemory]:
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
        row.status = "discarded"
        row.is_deleted = True
        row.deleted_at = datetime.now()
        self.session.flush()
