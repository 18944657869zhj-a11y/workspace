"""营养领域知识：换算规则、指南约束、兜底菜谱。

纯函数与常量，不碰数据库、不调模型，所有需要「按 100g 基准算实际营养」的地方都走这里。
"""

from __future__ import annotations

from typing import Any

from app.domain.models import Ingredient, NutritionFacts

# 通用膳食指南约束，注入各类菜谱/建议提示词作为背景
GUIDE = (
    "依据《中国居民膳食指南（2022）》："
    "每日 12 种以上食材，谷薯/蔬果/肉蛋/奶豆均衡，控油控盐控糖。"
)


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


def balance_score(facts: NutritionFacts) -> float:
    """均衡指数(0-10)：三大营养素供能比与膳食指南推荐(15%/30%/55%)的偏差。

    衡量的是「配比是否均衡」，不是「吃了多少」，所以单餐和全天都能用同一口径。
    ponytail: 只看宏量配比，暂不引入食物多样性与微量营养素评分。
    """
    protein = facts.protein_g * 4
    fat = facts.fat_g * 9
    carbs = facts.carbs_g * 4
    energy = protein + fat + carbs
    if energy <= 0:
        return 0.0
    # deviation 为三项供能比偏差之和的一半（0~1），映射到 0~10 分
    deviation = (
        abs(protein / energy - 0.15) + abs(fat / energy - 0.30) + abs(carbs / energy - 0.55)
    ) / 2
    return round(max(0.0, 10 * (1 - deviation)), 1)


def mock_recipes(meal_type: str) -> dict[str, Any]:
    """AI 不可用时的兜底菜谱，保证演示流程不中断。"""
    return {
        "recipes": [
            {
                "name": "番茄炒蛋",
                "calories": 240,
                "time_min": 15,
                "difficulty": "简单",
                "ingredients": [
                    {"name": "番茄", "amount": "2个"},
                    {"name": "鸡蛋", "amount": "3个"},
                ],
                "steps": ["番茄切块，鸡蛋打散加少许盐", "热油先炒蛋盛出", "下番茄炒出汁，回锅合炒", "调味出锅"],
            },
            {
                "name": "蒜蓉西兰花",
                "calories": 90,
                "time_min": 10,
                "difficulty": "简单",
                "ingredients": [
                    {"name": "西兰花", "amount": "半颗"},
                    {"name": "大蒜", "amount": "3瓣"},
                ],
                "steps": ["西兰花焯水 1 分钟", "蒜蓉爆香", "下西兰花大火快炒", "加盐出锅"],
            },
        ],
        "tip": "这一餐搭配了优质蛋白和蔬菜，记得再补一份主食哦。",
        "source": "mock",
    }
