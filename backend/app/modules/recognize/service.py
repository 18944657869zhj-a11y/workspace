"""识图用例入口：router 只调这里，再进 ai/recognize。"""

from __future__ import annotations

from app.modules.recognize import RecognizeResult, analyze_manual, recognize_image
from app.modules.ingredient.repository import get_default_repo
from app.modules.recognize.schemas import ManualFoodItem


class RecognizeService:
    @staticmethod
    def recognize_food(
        image_bytes: bytes,
        *,
        mime_type: str = "image/jpeg",
        meal_type: str = "lunch",
        people_count: int = 1,
    ) -> RecognizeResult:
        return recognize_image(
            image_bytes,
            mime_type=mime_type,
            meal_type=meal_type,
            people_count=people_count,
            repo=get_default_repo(),
        )

    @staticmethod
    def analyze_manual_meal(
        foods: list[ManualFoodItem],
        *,
        meal_type: str = "lunch",
        people_count: int = 1,
    ) -> RecognizeResult:
        return analyze_manual(
            foods, meal_type=meal_type, people_count=people_count, repo=get_default_repo()
        )
