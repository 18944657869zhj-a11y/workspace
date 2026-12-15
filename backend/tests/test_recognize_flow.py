"""recognize_flow 测试（mock 识别模型，不真调 API）。"""

from __future__ import annotations

import pytest

from app.modules.ingredient.repository import IngredientRepository
from app.modules.recognize.vision import RecognizedFood
from app.workflows.recognize_flow import recognize_image


class FakeVisionClient:
    """假识别客户端：返回固定结果。"""

    def __init__(self, foods: list[RecognizedFood]):
        self._foods = foods
        self.called_with: bytes | None = None

    def recognize(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> list[RecognizedFood]:
        self.called_with = image_bytes
        return self._foods


@pytest.fixture
def repo():
    return IngredientRepository.from_json()


class TestRecognizeFlow:
    def test_matched_foods_are_scaled_and_aggregated(self, repo):
        foods = [
            RecognizedFood(name="鸡蛋", weight_g=50, confidence=0.95),      # 72 kcal, 蛋白 6.7
            RecognizedFood(name="chicken breast", weight_g=150, confidence=0.9),  # 英文别名命中 199.5 kcal
        ]
        fake = FakeVisionClient(foods)
        result = recognize_image(b"fake-image", vision=fake, repo=repo)

        assert fake.called_with == b"fake-image"
        assert result.unmatched_names == []
        assert result.summary.calories == 272          # 72 + 199.5 -> 272
        assert result.summary.protein_g == 43.6        # 6.7 + 36.9
        assert result.foods[0].category == "肉蛋"
        assert result.foods[1].name == "鸡胸肉"         # 归一化为标准名

    def test_unmatched_food_is_reported_not_crashed(self, repo):
        foods = [
            RecognizedFood(name="鸡蛋", weight_g=50, confidence=0.9),
            RecognizedFood(name="螺蛳粉", weight_g=300, confidence=0.8),  # 库里没有
        ]
        result = recognize_image(b"img", vision=FakeVisionClient(foods), repo=repo)

        assert result.unmatched_names == ["螺蛳粉"]
        assert result.foods[1].nutrition is None
        assert result.summary.calories == 72            # 只算命中的鸡蛋

    def test_no_food_recognized_raises(self, repo):
        with pytest.raises(RuntimeError, match="未能识别"):
            recognize_image(b"img", vision=FakeVisionClient([]), repo=repo)
