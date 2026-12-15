"""recognize_flow：拍照 → 识别食材 → 匹配营养表 → 克重换算 → 结构化结果。"""

from __future__ import annotations

import re
from functools import partial
from typing import TypedDict

from langgraph.graph import END, StateGraph
from pydantic import BaseModel

from app.domain.models import Ingredient, NutritionFacts
from app.domain.nutrition import aggregate, balance_score, scale_to_weight
from app.modules.ingredient.repository import IngredientRepository, get_default_repo
from app.modules.recognize.schemas import ManualFoodItem
from app.modules.recognize.vision import RecognizedFood, VisionClient


class MatchedItem(BaseModel):
    name: str
    category: str | None                       # None = 未匹配到食材库
    weight_g: float
    confidence: float
    note: str = ""                             # 手动填写时的数量描述，如「2 份」
    ingredient: Ingredient | None = None       # 匹配到的食材，未匹配为 None
    nutrition: NutritionFacts | None = None    # 换算后营养，未匹配为 None


class RecognizeResult(BaseModel):
    meal_type: str = "lunch"
    people_count: int = 1
    foods: list[MatchedItem]
    unmatched_names: list[str] = []
    summary: NutritionFacts
    balance_score: float = 0.0
    happiness_index: float = 0.0
    comment: str = ""                          # 给前端的「膳食点评」文案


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


def _split_dish(name: str, repo: IngredientRepository) -> list[Ingredient]:
    """菜名 → 食材：整名匹配失败时，用「食材名/别名是菜名子串」兜底拆分。

    ponytail: 纯字符串拆分，只覆盖「番茄炒蛋 → 番茄」这类常见组合；
    模型按 prompt 直接返回基础食材时不会走到这里，无需更复杂的 NLP。
    """
    hits: list[Ingredient] = []
    for ing in sorted(repo.all(), key=lambda i: len(i.name), reverse=True):
        if ing in hits:
            continue
        if any(len(t) >= 2 and t in name for t in (ing.name, *ing.aliases)):
            hits.append(ing)
    return hits


def _match_node(state: RecognizeState, repo: IngredientRepository) -> RecognizeState:
    matched: list[MatchedItem] = []
    unmatched: list[str] = []
    for food in state["recognized"]:
        ingredient = repo.find_by_name(food.name)
        if ingredient is not None:
            matched.append(
                MatchedItem(
                    name=ingredient.name,
                    category=ingredient.category.label,
                    weight_g=food.weight_g,
                    confidence=food.confidence,
                    note=food.note,
                    ingredient=ingredient,
                )
            )
            continue
        # 整名没命中：尝试把菜名拆成多个基础食材，克重均摊
        parts = _split_dish(food.name, repo)
        if parts:
            share = round(food.weight_g / len(parts), 1)
            for part in parts:
                matched.append(
                    MatchedItem(
                        name=part.name,
                        category=part.category.label,
                        weight_g=share,
                        confidence=food.confidence,
                        note=food.note,
                        ingredient=part,
                    )
                )
            continue
        matched.append(
            MatchedItem(
                name=food.name,
                category=None,
                weight_g=food.weight_g,
                confidence=food.confidence,
                note=food.note,
                ingredient=None,
            )
        )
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


def _scores(summary: NutritionFacts, matched_count: int) -> tuple[float, float]:
    """均衡/快乐指数。均衡看供能比（与汇总接口同口径），快乐按食材丰富度粗算。"""
    return balance_score(summary), round(min(10.0, 5.0 + matched_count), 1)


def _comment(summary: NutritionFacts, matched_count: int, unmatched: list[str]) -> str:
    """生成给前端展示的膳食点评。"""
    text = (
        f"本餐识别到 {matched_count} 种食材，热量约 {round(summary.calories)} kcal，"
        f"蛋白质 {summary.protein_g:.1f}g、膳食纤维 {summary.fiber_g:.1f}g。"
    )
    if summary.fiber_g < 5:
        text += "蔬菜偏少，建议再加一份绿叶菜。"
    elif summary.protein_g >= 20:
        text += "蛋白质供应充足，荤素搭配比较均衡。"
    if unmatched:
        text += f"{'、'.join(unmatched)} 暂未收录营养数据，未计入汇总。"
    return text


def _to_result(final: RecognizeState, meal_type: str, people_count: int) -> RecognizeResult:
    """图跑完之后统一的产物组装，拍照与手填共用。"""
    summary = final["summary"] or NutritionFacts(calories=0)
    matched_count = sum(1 for item in final["matched_items"] if item.ingredient is not None)
    balance, happy = _scores(summary, matched_count)
    return RecognizeResult(
        meal_type=meal_type,
        people_count=people_count,
        foods=final["matched_items"],
        unmatched_names=final["unmatched_names"],
        summary=summary,
        balance_score=balance,
        happiness_index=happy,
        comment=_comment(summary, matched_count, final["unmatched_names"]),
    )


def build_recognize_flow(
    vision: VisionClient | None = None,
    repo: IngredientRepository | None = None,
):
    """构建固定流程：识别 → 匹配 → 换算。"""
    vision = vision or VisionClient()
    repo = repo or get_default_repo()

    builder = StateGraph(RecognizeState)
    builder.add_node("recognize", partial(_recognize_node, vision=vision))
    builder.add_node("match", partial(_match_node, repo=repo))
    builder.add_node("calc", _calc_node)
    builder.set_entry_point("recognize")
    builder.add_edge("recognize", "match")
    builder.add_edge("match", "calc")
    builder.add_edge("calc", END)
    return builder.compile()


def build_manual_flow(repo: IngredientRepository | None = None):
    """无图直接填：跳过识别节点，直接复用匹配 → 换算。"""
    repo = repo or get_default_repo()

    builder = StateGraph(RecognizeState)
    builder.add_node("match", partial(_match_node, repo=repo))
    builder.add_node("calc", _calc_node)
    builder.set_entry_point("match")
    builder.add_edge("match", "calc")
    builder.add_edge("calc", END)
    return builder.compile()


def _manual_to_foods(items: list[ManualFoodItem]) -> list[RecognizedFood]:
    """手填条目 → 待匹配食材。

    填了主要食材就按食材均摊克重（番茄炒蛋 200g → 番茄 100g + 鸡蛋 100g），
    没填就整条丢给匹配节点的拆菜名兜底；置信度固定 1.0，因为是用户自己填的。
    """
    foods: list[RecognizedFood] = []
    for item in items:
        note = f"{item.quantity}{item.unit}".strip()
        parts = [p for p in re.split(r"[、,，;；/／\s]+", item.ingredients) if p]
        if not parts:
            foods.append(
                RecognizedFood(name=item.name, weight_g=item.weight_g, confidence=1.0, note=note)
            )
            continue
        share = round(item.weight_g / len(parts), 1)
        for part in parts:
            foods.append(RecognizedFood(name=part, weight_g=share, confidence=1.0, note=note))
    return foods


def analyze_manual(
    items: list[ManualFoodItem],
    *,
    meal_type: str = "lunch",
    people_count: int = 1,
    repo: IngredientRepository | None = None,
) -> RecognizeResult:
    """功能入口：手填食物 → 匹配 + 换算 + 汇总，产物与拍照识别完全一致。"""
    state = _initial_state(b"", "image/jpeg")
    state["recognized"] = _manual_to_foods(items)
    final = build_manual_flow(repo).invoke(state)
    return _to_result(final, meal_type, people_count)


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
    return _to_result(final, meal_type, people_count)
