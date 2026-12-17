"""菜谱推荐：LangGraph「收集 → 评估 → 生成」；同步入口复用同一套提示词。

上下文由 modules 组装为 RecipeContext 再传入；本模块不 import app.modules。
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from app.ai.recipe.types import RecipeContext
from app.common.sse import delta_event, done_event, stage_event
from app.domain.nutrition import GUIDE, mock_recipes
from app.llm.chat import get_chat_model
from app.llm.trace import trace_config

STAGE_NAMES = {
    "collect": "看看你最近吃了些啥",
    "assess": "考虑营养需求和口味",
    "compose": "交给饭搭子，即将呈现",
}

_HISTORY_LIMIT = 6
MODE_EAT = "eat"
MODE_COOK = "cook"

_FORMAT_TAIL = "最后再给两行：\n合计：预计用时（做菜模式只写时间，不写热量）\n小提示：一句操作提醒"


class RecipeState(TypedDict, total=False):
    user_id: int
    mode: str
    dishes: int
    meal_type: str
    people: int
    ingredients: str
    skill: str
    stock: str
    recent: list[str]
    favorite_items: list[str]
    gaps: list[str]
    guide: str
    answer: str
    messages: Annotated[list[AnyMessage], add_messages]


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


def _user_prompt(state: RecipeState) -> str:
    latest = state["messages"][-1].text if state.get("messages") else ""
    common = (
        f"用户这一轮的要求：{latest}\n"
        f"餐次：{state['meal_type']}，人数：{state['people']}，菜品数：{state.get('dishes', 3)}。"
    )
    if state.get("mode") == MODE_COOK:
        return common + f"用户手上的食材：{state['stock']}。厨艺水平：{state.get('skill') or '未说明'}。"
    return common + (
        f"冰箱情况：\n{state['stock']}\n"
        f"最近三天吃过的：{'、'.join(state['recent']) or '无记录'}；"
        f"常吃：{'、'.join(state['favorite_items']) or '暂无'}。"
        f"今天还缺：{'、'.join(state['gaps']) or '基本达标'}。\n\n膳食指南参考：\n{state['guide']}"
    )


def _apply_context(state: RecipeState, ctx: RecipeContext | None) -> RecipeState:
    if state.get("mode") == MODE_COOK:
        stock = state.get("ingredients") or "（用户没指定，按家常菜搭配）"
        return {**state, "stock": stock, "recent": [], "favorite_items": [], "gaps": [], "guide": ""}
    ctx = ctx or RecipeContext()
    stock = state.get("ingredients") or ctx.fridge_text
    return {
        **state,
        "stock": stock,
        "recent": list(ctx.recent_names),
        "favorite_items": list(ctx.favorite_names),
        "gaps": list(ctx.gaps),
        "guide": ctx.guide,
    }


async def _collect(state: RecipeState) -> dict[str, Any]:
    # 上下文已由调用方写入 state；节点只负责 SSE 阶段语义
    return {}


async def _assess(state: RecipeState) -> dict[str, Any]:
    return {}


async def _compose(state: RecipeState) -> dict[str, Any]:
    if state.get("mode") == MODE_COOK:
        system = _cook_prompt(state["meal_type"], state["people"], state.get("dishes", 2), state.get("skill", ""))
    else:
        system = _eat_prompt(state["meal_type"], state["people"], state.get("dishes", 3))
    history = state["messages"][:-1][-_HISTORY_LIMIT:]
    message = await get_chat_model().ainvoke(
        [SystemMessage(system), *history, HumanMessage(_user_prompt(state))],
        config=trace_config("recipe_compose", feature="recipe", user_id=state.get("user_id")),
    )
    return {"answer": message.text, "messages": [message]}


def _build(checkpointer: Any | None = None) -> Any:
    graph = StateGraph(RecipeState)
    graph.add_node("collect", _collect)
    graph.add_node("assess", _assess)
    graph.add_node("compose", _compose)
    graph.add_edge(START, "collect")
    graph.add_edge("collect", "assess")
    graph.add_edge("assess", "compose")
    graph.add_edge("compose", END)
    return graph.compile(checkpointer=checkpointer or InMemorySaver())


recipe_graph = _build()


def init_recipe_graph(checkpointer: Any) -> None:
    global recipe_graph
    recipe_graph = _build(checkpointer)


def _recipes_to_text(data: dict[str, Any], meal_type: str) -> str:
    lines = [
        "推荐配餐：",
        f"餐次：{meal_type}",
        "以下是推荐的居家菜品，可通过【任意门】按钮复制名称，前往各平台 App 观看视频或图文做法。",
    ]
    for index, recipe in enumerate(data.get("recipes", []), start=1):
        steps = "；".join(recipe.get("steps", []))
        names = "、".join(i.get("name", "") for i in recipe.get("ingredients", []) if i.get("name"))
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
    """非流式入口：上下文由调用方传入。"""
    state: RecipeState = _apply_context(
        {
            "user_id": user_id,
            "mode": MODE_EAT,
            "dishes": dishes,
            "meal_type": meal_type,
            "people": people_count,
            "ingredients": ingredients,
            "messages": [HumanMessage(f"帮我推荐{meal_type}菜单，{people_count}人用餐。")],
        },
        ctx,
    )
    try:
        message = get_chat_model().invoke(
            [SystemMessage(_eat_prompt(meal_type, people_count, dishes)), HumanMessage(_user_prompt(state))],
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
) -> Any:
    config = trace_config("recipe_graph", feature="recipe", user_id=user_id)
    config["configurable"] = {"thread_id": thread_id or uuid4().hex}
    state: RecipeState = _apply_context(
        {
            "user_id": user_id,
            "mode": mode,
            "dishes": dishes,
            "meal_type": meal_type,
            "people": people_count,
            "ingredients": ingredients,
            "skill": skill,
            "messages": [HumanMessage(followup or f"帮我推荐{meal_type}菜单，{people_count}人用餐。")],
        },
        ctx,
    )
    try:
        composing = False
        async for stream_mode, payload in recipe_graph.astream(
            state, stream_mode=["updates", "messages"], config=config
        ):
            if stream_mode == "updates":
                for node in payload:
                    if node == "assess" and mode == MODE_COOK:
                        continue
                    name = STAGE_NAMES.get(node)
                    if name:
                        yield stage_event(name)
            else:
                chunk, _metadata = payload
                text = chunk.text
                if not text:
                    continue
                if not composing:
                    composing = True
                    yield stage_event("整理和编写")
                yield delta_event(text)
    except Exception:  # noqa: BLE001
        yield delta_event(_recipes_to_text(mock_recipes(meal_type), meal_type))
    yield done_event()
