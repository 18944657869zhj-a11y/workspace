"""营养换算逻辑（纯函数）。

作为 recognize_flow 的下游节点：
- scale_to_weight：每 100g 基准 × 克重 → 该食材实际营养
- aggregate：多条已换算条目求和 → 一餐/一天汇总
- estimate_weight：无克重时用食材单份重量兜底
"""

from __future__ import annotations

from app.domain.models import Ingredient, NutritionFacts


def scale_to_weight(nutrition_per_100g: NutritionFacts, weight_g: float, *, do_round: bool = True) -> NutritionFacts:
    """按克重换算：换算值 = per_100g 值 × (克重 / 100)。"""
    if weight_g < 0:
        raise ValueError(f"克重不能为负：{weight_g}")
    result = nutrition_per_100g.scale(weight_g / 100.0)
    return result.round() if do_round else result


def aggregate(facts: list[NutritionFacts], *, do_round: bool = True) -> NutritionFacts:
    """聚合多条营养事实：逐营养素求和。"""
    if not facts:
        return NutritionFacts(calories=0, protein_g=0, fat_g=0, carbs_g=0, fiber_g=0)
    total = facts[0]
    for f in facts[1:]:
        total = total + f
    return total.round() if do_round else total


def estimate_weight(ingredient: Ingredient) -> float:
    """克重估算兜底：无克重时用食材常用单份重量。"""
    return ingredient.unit_weight_g
