from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.agents import run_assistant
from app.modules.assistant.tools import build_assistant_tools


class AssistantService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def chat(
        self,
        user_id: int,
        message: str,
        forced_intent: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        return run_assistant(
            user_id=user_id,
            message=message,
            forced_intent=forced_intent,
            tools=build_assistant_tools(self.session, user_id),
            session_id=session_id,
        )
