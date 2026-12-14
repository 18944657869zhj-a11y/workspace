"""recognize_flow：拍照 → 识别食材 → 匹配营养表 → 克重换算 → 结构化结果。"""

from __future__ import annotations

from functools import partial
from typing import TypedDict

from langgraph.graph import END, StateGraph
from pydantic import BaseModel

from app.domain.models import Ingredient, NutritionFacts
from app.services.ingredient_repo import IngredientRepository
from app.services.nutrition_calc import aggregate, scale_to_weight
from app.services.vision_client import RecognizedFood, VisionClient


class MatchedItem(BaseModel):
    name: str
    category: str | None                       # None = 未匹配到食材库
    weight_g: float
    confidence: float
    ingredient: Ingredient | None = None       # 匹配到的食材，未匹配为 None
    nutrition: NutritionFacts | None = None    # 换算后营养，未匹配为 None


class RecognizeResult(BaseModel):
    meal_type: str = "lunch"
    people_count: int = 1
    foods: list[MatchedItem]
    unmatched_names: list[str] = []
    summary: NutritionFacts
    balance_score: float = 0.0                 # report_flow 接入后现算
    happiness_index: float = 0.0


class RecognizeState(TypedDict):
    image_bytes: bytes
    mime_type: str
    recognized: list[RecognizedFood]
    matched_items: list[MatchedItem]
    unmatched_names: list[str]
    summary: NutritionFacts | None
    error: str | None


def _initial_state(image_bytes: bytes, mime_type: str) -> RecognizeState:
    return {
        "image_bytes": image_bytes,
        "mime_type": mime_type,
        "recognized": [],
        "matched_items": [],
        "unmatched_names": [],
        "summary": None,
        "error": None,
    }


def _recognize_node(state: RecognizeState, vision: VisionClient) -> RecognizeState:
    try:
        recognized = vision.recognize(state["image_bytes"], state["mime_type"])
        return {**state, "recognized": recognized, "error": None if recognized else "未能识别出食物"}
    except Exception as exc:  # noqa: BLE001 —— 统一转成可读错误
        return {**state, "recognized": [], "error": f"识别失败：{exc}"}


def _match_node(state: RecognizeState, repo: IngredientRepository) -> RecognizeState:
    matched: list[MatchedItem] = []
    unmatched: list[str] = []
    for food in state["recognized"]:
        ingredient = repo.find_by_name(food.name)
        matched.append(
            MatchedItem(
                name=ingredient.name if ingredient else food.name,
                category=ingredient.category.label if ingredient else None,
                weight_g=food.weight_g,
                confidence=food.confidence,
                ingredient=ingredient,
            )
        )
        if ingredient is None:
            unmatched.append(food.name)
    return {**state, "matched_items": matched, "unmatched_names": unmatched}


def _calc_node(state: RecognizeState) -> RecognizeState:
    facts: list[NutritionFacts] = []
    items: list[MatchedItem] = []
    for item in state["matched_items"]:
        if item.ingredient is None:
            items.append(item)  # 未匹配，不参与换算
            continue
        nutrition = scale_to_weight(item.ingredient.per_100g, item.weight_g)
        facts.append(nutrition)
        items.append(item.model_copy(update={"nutrition": nutrition}))
    return {**state, "matched_items": items, "summary": aggregate(facts)}


def build_recognize_flow(
    vision: VisionClient | None = None,
    repo: IngredientRepository | None = None,
):
    """构建固定流程：识别 → 匹配 → 换算。"""
    vision = vision or VisionClient()
    repo = repo or IngredientRepository.from_json()

    builder = StateGraph(RecognizeState)
    builder.add_node("recognize", partial(_recognize_node, vision=vision))
    builder.add_node("match", partial(_match_node, repo=repo))
    builder.add_node("calc", _calc_node)
    builder.set_entry_point("recognize")
    builder.add_edge("recognize", "match")
    builder.add_edge("match", "calc")
    builder.add_edge("calc", END)
    return builder.compile()


def recognize_image(
    image_bytes: bytes,
    *,
    meal_type: str = "lunch",
    people_count: int = 1,
    mime_type: str = "image/jpeg",
    vision: VisionClient | None = None,
    repo: IngredientRepository | None = None,
) -> RecognizeResult:
    """功能入口：一张图 → 识别 + 匹配 + 换算 + 汇总。"""
    final = build_recognize_flow(vision, repo).invoke(_initial_state(image_bytes, mime_type))
    if final["error"] and not final["matched_items"]:
        raise RuntimeError(final["error"])
    return RecognizeResult(
        meal_type=meal_type,
        people_count=people_count,
        foods=final["matched_items"],
        unmatched_names=final["unmatched_names"],
        summary=final["summary"] or NutritionFacts(calories=0),
    )
