"""菜谱上下文由 modules 组装，且要求带 user_id。"""

from __future__ import annotations

import inspect

from app.modules.kitchen import recipe_flow as recipe
from app.modules.nutrition.service import NutritionService


def test_context_helpers_require_user_id() -> None:
    params = inspect.signature(recipe.recent_item_names).parameters
    assert "user_id" in params
    assert "session" in params

    build_params = inspect.signature(recipe.build_recipe_context).parameters
    assert "user_id" in build_params
    assert "session" in build_params

    gap_params = inspect.signature(NutritionService.gap_labels).parameters
    assert "user_id" in gap_params
