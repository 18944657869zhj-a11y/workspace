"""营养换算逻辑单元测试。"""

from __future__ import annotations

import pytest

from app.domain.models import NutritionFacts
from app.services.nutrition_calc import aggregate, estimate_weight, scale_to_weight
from app.services.ingredient_repo import IngredientRepository


@pytest.fixture(scope="module")
def repo() -> IngredientRepository:
    return IngredientRepository.from_json()


class TestScaleToWeight:
    def test_scale_200g(self):
        per_100g = NutritionFacts(calories=100, protein_g=10, fat_g=5, carbs_g=20, fiber_g=2)
        result = scale_to_weight(per_100g, 200)
        assert result.calories == 200
        assert result.protein_g == 20
        assert result.fat_g == 10
        assert result.carbs_g == 40
        assert result.fiber_g == 4

    def test_scale_50g(self):
        per_100g = NutritionFacts(calories=144, protein_g=13.3, fat_g=8.8, carbs_g=2.8, fiber_g=0)
        result = scale_to_weight(per_100g, 50)
        assert result.calories == 72
        assert result.protein_g == 6.7  # 13.3 * 0.5 = 6.65 -> 6.7
        assert result.fat_g == 4.4

    def test_scale_negative_weight_raises(self):
        with pytest.raises(ValueError):
            scale_to_weight(NutritionFacts(calories=100), -1)

    def test_scale_preserves_extra(self):
        per_100g = NutritionFacts(calories=100, extra={"calcium": 50})
        result = scale_to_weight(per_100g, 200)
        assert result.extra["calcium"] == 100


class TestAggregate:
    def test_aggregate_empty(self):
        result = aggregate([])
        assert result.calories == 0
        assert result.protein_g == 0

    def test_aggregate_sums(self):
        a = NutritionFacts(calories=100, protein_g=10, fat_g=5, carbs_g=20, fiber_g=2)
        b = NutritionFacts(calories=50, protein_g=5, fat_g=2, carbs_g=10, fiber_g=1)
        result = aggregate([a, b])
        assert result.calories == 150
        assert result.protein_g == 15
        assert result.fat_g == 7
        assert result.carbs_g == 30
        assert result.fiber_g == 3


class TestEstimateWeight:
    def test_uses_unit_weight(self, repo):
        egg = repo.find_by_name("鸡蛋")
        assert egg is not None
        assert estimate_weight(egg) == 50

    def test_default_unit_weight(self, repo):
        chicken = repo.find_by_name("鸡胸肉")
        assert chicken is not None
        assert estimate_weight(chicken) == 100


class TestEndToEnd:
    """模拟 recognize_flow 下游：识别出食材 → 换算 → 聚合。"""

    def test_egg_and_chicken_meal(self, repo):
        egg = repo.find_by_name("鸡蛋")
        chicken = repo.find_by_name("鸡胸肉")
        assert egg is not None and chicken is not None

        egg_facts = scale_to_weight(egg.per_100g, 50)      # 一个鸡蛋 ≈ 50g
        chicken_facts = scale_to_weight(chicken.per_100g, 150)  # 150g 鸡胸
        total = aggregate([egg_facts, chicken_facts])

        # 鸡蛋 72 kcal + 鸡胸 133*1.5=199.5 -> 199.5；合计约 271.5 -> 272
        assert total.calories == 272
        # 蛋白 6.7 + 36.9 = 43.6
        assert total.protein_g == 43.6
