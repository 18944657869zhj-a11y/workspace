"""食材库查询单元测试。"""

from __future__ import annotations

import pytest

from app.domain.models import Category
from app.modules.ingredient.repository import IngredientRepository


@pytest.fixture(scope="module")
def repo() -> IngredientRepository:
    return IngredientRepository.from_json()


class TestLoading:
    def test_loaded_50_ingredients(self, repo):
        assert len(repo) == 50

    def test_all_fields_present(self, repo):
        for ing in repo.all():
            assert ing.name
            assert ing.per_100g.calories >= 0
            assert ing.unit_weight_g > 0


class TestFindByName:
    def test_exact_standard_name(self, repo):
        assert repo.find_by_name("鸡胸肉").id == 31

    def test_alias_match(self, repo):
        # 「鸡胸」是「鸡胸肉」的别名
        assert repo.find_by_name("鸡胸").id == 31

    def test_english_alias(self, repo):
        assert repo.find_by_name("chicken breast").id == 31

    def test_not_found(self, repo):
        assert repo.find_by_name("不存在的食材") is None


class TestSearch:
    def test_keyword_chicken(self, repo):
        results = repo.search("鸡")
        names = {i.name for i in results}
        assert "鸡胸肉" in names and "鸡蛋" in names and "鸡腿肉" in names

    def test_filter_by_category(self, repo):
        results = repo.search("", category=Category.MEAT_EGG)
        assert len(results) == 10  # 肉蛋类共 10 种
        assert all(i.category == Category.MEAT_EGG for i in results)

    def test_category_coverage(self, repo):
        categories = {i.category for i in repo.all()}
        assert categories == {
            Category.STAPLE,
            Category.VEGETABLE_FRUIT,
            Category.MEAT_EGG,
            Category.OTHER,
        }
