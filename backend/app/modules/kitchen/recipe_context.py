"""组装菜谱上下文：查库在 modules，结果以 RecipeContext 交给 ai.recipe。"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.ai.recipe.types import RecipeContext
from app.domain.nutrition import GUIDE
from app.modules.fridge.service import FridgeService
from app.modules.meals.repository import MealRepository
from app.modules.nutrition.service import LABELS, NutritionService
from app.rag import search


def recent_item_names(session: Session, user_id: int, days: int = 3) -> list[str]:
    repo = MealRepository(session)
    today = date.today()
    return [
        row.name
        for offset in range(days)
        for row in repo.list_items_by_date(today - timedelta(days=offset), user_id=user_id)
    ]


def guide_text(query: str, top_k: int = 3) -> str:
    try:
        hits = search(query, top_k=top_k)
    except Exception:  # noqa: BLE001
        return GUIDE
    return "\n".join(f"- {hit.section}：{hit.text[:120]}" for hit in hits) or GUIDE


def build_recipe_context(
    session: Session,
    user_id: int,
    *,
    meal_type: str,
    ingredients: str = "",
    recent_days: int = 3,
) -> RecipeContext:
    """吃什么模式：冰箱 + 近期饮食 + 营养缺口 + 指南片段。"""
    stock = ingredients.strip() or FridgeService(session).recipe_stock_text(user_id)
    recent = recent_item_names(session, user_id, recent_days)
    favorites = [name for name, _ in Counter(recent).most_common(3)]
    gaps = NutritionService(session).gap_labels(user_id)
    guide = guide_text(f"{meal_type} 补充 {'、'.join(gaps) or '平衡膳食'}")
    return RecipeContext(
        fridge_text=stock,
        recent_names=recent,
        favorite_names=favorites,
        gaps=gaps,
        guide=guide,
    )
