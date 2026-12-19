"""菜谱推荐：查库拼上下文 → 单次 LLM 生成（同步 / 流式）。"""

from __future__ import annotations

from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy.orm import Session

from app.common.sse import delta_event, done_event
from app.domain.nutrition import GUIDE, mock_recipes
from app.llm.chat import get_chat_model
from app.llm.trace import trace_config
from app.modules.fridge.service import FridgeService
from app.modules.meals.repository import MealRepository
from app.modules.nutrition.service import NutritionService
from app.rag import search

MODE_EAT = "eat"
MODE_COOK = "cook"

_FORMAT_TAIL = (
    "最后再给两行：\n合计：预计用时（做菜模式只写时间，不写热量）\n小提示：一句操作提醒"
)


@dataclass(frozen=True)
class RecipeContext:
    fridge_text: str = ""
    recent_names: list[str] = field(default_factory=list)
    favorite_names: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    guide: str = ""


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
    gaps = NutritionService(session).gap_labels(user_id)
    return RecipeContext(
        fridge_text=stock,
        recent_names=recent,
        favorite_names=[name for name, _ in Counter(recent).most_common(3)],
        gaps=gaps,
        guide=guide_text(f"{meal_type} 补充 {'、'.join(gaps) or '平衡膳食'}"),
    )


def _eat_prompt(meal_type: str, people: int, dishes: int) -> str:
    return (
        "你是营养师，任务是帮用户决定这一餐吃什么。" + GUIDE
        + f"给 {people} 人配 {dishes} 道菜：1 道主菜（荤或半荤）、1 道蔬菜、其余按今天缺的营养补（汤/主食/豆制品）。"
        + "先看冰箱里临期的食材，能用的优先用掉；其余食材按营养缺口、口味和家常程度自行搭配，"
        + "不必全部来自冰箱，也不要把冰箱里过期的东西写进菜里。"
        + "避开用户过敏原和忌口，别和最近三天吃过的重样。"
        + "**不要写做法和步骤**，用户只要一个决定；每道菜给一句「理由」，讲清为什么今天吃它。"
        + "严格按下面的纯文本格式输出，不要 Markdown、不要 JSON、不要代码块，"
        + f"菜品段共 {dishes} 段、序号从 1 连续递增：\n"
        + "推荐配餐：\n"
        + f"餐次：{meal_type} · {dishes} 道\n"
        + "菜品1：菜名\n"
        + "食材：食材A、食材B、食材C\n"
        + "理由：一句话说清为什么今天吃它\n"
        + "耗时：25分钟 · 约350kcal\n"
        + "最后两行：\n"
        + "合计：整餐约X kcal，覆盖N种食材\n"
        + "小提示：一句搭配建议"
    )


def _cook_prompt(meal_type: str, people: int, dishes: int, skill: str) -> str:
    level = {
        "摊手": "基本不下厨：优先免明火、少步骤、能一锅出的做法，别要求刀工",
        "新手": "能做熟但怕火候：写清时间、火力和「什么样算熟了」",
        "能手": "家常菜熟练：可以写翻炒、勾芡、收汁，步骤可紧凑些",
        "大师": "追求出品：补一句关键技法或口感判断，比如油温、上色、去腥",
    }.get(skill or "", "按普通家常水平写")
    return (
        "你是厨师，任务是把用户手上的食材做成能照着做的菜。"
        + f"给 {people} 人做 {dishes} 道菜，用户的厨艺水平是「{skill or '未说明'}」——{level}。"
        + "只用用户提供的食材和常见油盐酱醋；确实需要额外常备调料时，写进「用量」里让用户自己补。"
        + "步骤写清火候、时间和判断标准（例如「中火 2 分钟至边缘微焦」），不要讲营养道理、不要推荐别的菜。"
        + "严格按下面的纯文本格式输出，不要 Markdown、不要 JSON、不要代码块，"
        + f"菜品段共 {dishes} 段、序号从 1 连续递增：\n"
        + "大厨菜单：\n"
        + f"餐次：{meal_type} · {dishes} 道 · {skill or '家常'}\n"
        + "菜品1：菜名\n"
        + "食材：食材A、食材B\n"
        + "用量：食材A 200g、食材B 2 个\n"
        + "做法及耗时：热锅下油中火炒 1 分钟。；倒入食材A翻炒至断生。；总耗时X分钟\n"
        + _FORMAT_TAIL
    )


def _user_text(
    *,
    mode: str,
    request: str,
    meal_type: str,
    people: int,
    dishes: int,
    skill: str,
    ctx: RecipeContext,
) -> str:
    head = f"用户这一轮的要求：{request}\n餐次：{meal_type}，人数：{people}，菜品数：{dishes}。"
    if mode == MODE_COOK:
        return head + f"用户手上的食材：{ctx.fridge_text}。厨艺水平：{skill or '未说明'}。"
    return head + (
        f"冰箱情况：\n{ctx.fridge_text}\n"
        f"最近三天吃过的：{'、'.join(ctx.recent_names) or '无记录'}；"
        f"常吃：{'、'.join(ctx.favorite_names) or '暂无'}。"
        f"今天还缺：{'、'.join(ctx.gaps) or '基本达标'}。\n\n膳食指南参考：\n{ctx.guide}"
    )


def _with_ingredients(ctx: RecipeContext, ingredients: str, mode: str) -> RecipeContext:
    if mode == MODE_COOK:
        return RecipeContext(fridge_text=ingredients or "（用户没指定，按家常菜搭配）")
    if not ingredients.strip():
        return ctx
    return RecipeContext(
        fridge_text=ingredients,
        recent_names=list(ctx.recent_names),
        favorite_names=list(ctx.favorite_names),
        gaps=list(ctx.gaps),
        guide=ctx.guide,
    )


def _recipes_to_text(data: dict[str, Any], meal_type: str) -> str:
    lines = [
        "推荐配餐：",
        f"餐次：{meal_type}",
        "以下是推荐的居家菜品，可通过【任意门】按钮复制名称，前往各平台 App 观看视频或图文做法。",
    ]
    for index, recipe in enumerate(data.get("recipes", []), start=1):
        steps = "；".join(recipe.get("steps", []))
        names = "、".join(
            i.get("name", "") for i in recipe.get("ingredients", []) if i.get("name")
        )
        lines.append(f"菜品{index}：{recipe.get('name', '')}")
        if names:
            lines.append(f"食材：{names}")
        lines.append(f"做法及耗时：{steps}。；总耗时{recipe.get('time_min', 0)}分钟")
    if data.get("tip"):
        lines.append(f"小提示：{data['tip']}")
    return "\n".join(lines)


def suggest_recipes_sync(
    user_id: int,
    meal_type: str,
    people_count: int,
    ingredients: str = "",
    dishes: int = 3,
    ctx: RecipeContext | None = None,
) -> dict[str, Any]:
    ctx = _with_ingredients(ctx or RecipeContext(), ingredients, MODE_EAT)
    request = f"帮我推荐{meal_type}菜单，{people_count}人用餐。"
    try:
        message = get_chat_model().invoke(
            [
                SystemMessage(_eat_prompt(meal_type, people_count, dishes)),
                HumanMessage(
                    _user_text(
                        mode=MODE_EAT,
                        request=request,
                        meal_type=meal_type,
                        people=people_count,
                        dishes=dishes,
                        skill="",
                        ctx=ctx,
                    )
                ),
            ],
            config=trace_config("recipe_sync", feature="recipe", user_id=user_id),
        )
        return {"text": message.text, "tip": "", "recipes": [], "source": "llm"}
    except Exception as exc:  # noqa: BLE001
        mock = mock_recipes(meal_type)
        mock["tip"] = f"AI 暂不可用（{exc}），这是示例菜谱"
        mock["text"] = _recipes_to_text(mock, meal_type)
        mock["source"] = "mock"
        return mock


async def stream_recipes(
    user_id: int,
    meal_type: str,
    people_count: int,
    ingredients: str = "",
    skill: str = "",
    followup: str = "",
    thread_id: str = "",
    mode: str = MODE_EAT,
    dishes: int = 3,
    ctx: RecipeContext | None = None,
) -> AsyncIterator[dict[str, Any]]:
    _ = thread_id
    ctx = _with_ingredients(ctx or RecipeContext(), ingredients, mode)
    request = followup or f"帮我推荐{meal_type}菜单，{people_count}人用餐。"
    system = (
        _cook_prompt(meal_type, people_count, dishes, skill)
        if mode == MODE_COOK
        else _eat_prompt(meal_type, people_count, dishes)
    )
    user = _user_text(
        mode=mode,
        request=request,
        meal_type=meal_type,
        people=people_count,
        dishes=dishes,
        skill=skill,
        ctx=ctx,
    )
    try:
        async for chunk in get_chat_model().astream(
            [SystemMessage(system), HumanMessage(user)],
            config=trace_config("recipe_stream", feature="recipe", user_id=user_id),
        ):
            if chunk.text:
                yield delta_event(chunk.text)
    except Exception:  # noqa: BLE001
        yield delta_event(_recipes_to_text(mock_recipes(meal_type), meal_type))
    yield done_event()
