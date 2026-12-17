from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.ai.assistant import run_assistant
from app.modules.fridge.service import FridgeService
from app.modules.knowledge.schemas import AskIn
from app.modules.knowledge.service import KnowledgeService


class AssistantService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def chat(self, user_id: int, message: str, forced_intent: str | None = None) -> dict[str, Any]:
        session = self.session

        def fridge_alerts() -> dict[str, Any]:
            return FridgeService(session).alerts(user_id=user_id)

        def ask_guide(question: str) -> dict[str, Any]:
            return KnowledgeService().ask(AskIn(question=question, top_k=4))

        return run_assistant(
            user_id=user_id,
            message=message,
            forced_intent=forced_intent,
            hooks={"fridge_alerts": fridge_alerts, "ask_guide": ask_guide},
        )
