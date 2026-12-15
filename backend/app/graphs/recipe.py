"""菜谱推荐流程：LangGraph 编排「收集上下文 → 评估 → 生成」。

节点里的 DB / Milvus 调用是同步的，用 asyncio.to_thread 丢线程池，避免阻塞事件循环；
token 不节点内消费，靠 LangGraph 的 messages 流模式直接透给 SSE。

带 checkpointer 后，同一个 thread_id 的多轮请求会共享 messages：
用户「少放辣」「换个更快的做法」这类追问能接住上一版结果，不必重传上下文。
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, TypedDict
from uuid import uuid4

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from app.common.sse import delta_event, done_event, stage_event
from app.domain.nutrition import GUIDE, mock_recipes
from app.graphs.context import (
    favorites,
    fridge_stock,
    guide_context,
    recent_item_names,
    today_gaps,
)
from app.llm.chat import get_chat_model
from app.llm.trace import trace_config

# 节点 → 前端阶段名（节点真实跑完才推）
STAGE_NAMES = {
    "collect": "看看你最近吃了些啥",
    "assess": "考虑营养需求和口味",
    "compose": "交给饭搭子，即将呈现",
}

# 多轮时留给模型的历史条数：一问一答算两条，这里保留最近三轮
_HISTORY_LIMIT = 6


class RecipeState(TypedDict, total=False):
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


def _system_prompt(meal_type: str, people: int) -> str:
    return (
        "你是营养师和厨师。" + GUIDE
        + f"为用户{meal_type}写 2 道家常菜的推荐（人数 {people}），优先用现有食材。"
        + "只写 2 道菜；每道菜的做法不超过 4 个步骤、每步不超过 20 字；全文不超过 300 字。"
        + "如果用户在上一版基础上提了新要求（少辣、换食材、更快、更省等），就在上一版基础上调整，"
        + "仍然输出完整的一版，不要只说改了什么。"
        + "严格按下面的纯文本格式输出，不要 Markdown、不要 JSON、不要代码块：\n"
        + "推荐配餐：\n"
        + f"餐次：{meal_type}\n"
        + "以下是推荐的居家菜品，可通过【任意门】按钮复制名称，前往各平台 App 观看视频或图文做法。\n"
        + "菜品1：菜名\n"
        + "做法及耗时：第一步。；第二步。；第三步。；总耗时X分钟\n"
        + "菜品2：菜名\n"
        + "做法及耗时：第一步。；第二步。；总耗时X分钟\n"
        + "小提示：一句营养建议"
    )


def _user_prompt(state: RecipeState) -> str:
    """本轮用户原话 + 真实上下文；历史轮次由 messages 一并带给模型。"""
    latest = state["messages"][-1].text if state.get("messages") else ""
    return (
        f"用户这一轮的要求：{latest}\n"
        f"餐次：{state['meal_type']}，人数：{state['people']}。可用食材：{state['stock']}。"
        f"厨艺水平：{state.get('skill') or '未说明'}。"
        f"最近三天吃过的：{'、'.join(state['recent']) or '无记录'}；"
        f"常吃：{'、'.join(state['favorite_items']) or '暂无'}。"
        f"今天还缺：{'、'.join(state['gaps']) or '基本达标'}。\n\n膳食指南参考：\n{state['guide']}"
    )


async def _collect(state: RecipeState) -> dict[str, Any]:
    stock = state.get("ingredients") or await asyncio.to_thread(fridge_stock)
    recent = await asyncio.to_thread(recent_item_names, 3)
    return {"stock": stock, "recent": recent, "favorite_items": await asyncio.to_thread(favorites, 3, 3)}


async def _assess(state: RecipeState) -> dict[str, Any]:
    gaps = await asyncio.to_thread(today_gaps)
    query = f"{state['meal_type']} 补充 {'、'.join(gaps) or '平衡膳食'}"
    return {"gaps": gaps, "guide": await asyncio.to_thread(guide_context, query)}


async def _compose(state: RecipeState) -> dict[str, Any]:
    # 历史轮次（不含本轮）留给模型对齐上下文，本轮问题用带真实数据的完整版
    history = state["messages"][:-1][-_HISTORY_LIMIT:]
    message = await get_chat_model().ainvoke(
        [SystemMessage(_system_prompt(state["meal_type"], state["people"])), *history, HumanMessage(_user_prompt(state))]
    )
    # 回写 messages：下一轮追问才看得到这一版推荐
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
    # 没注入持久化检查点时退化为内存版，脚本与测试不必依赖 MySQL
    return graph.compile(checkpointer=checkpointer or InMemorySaver())


recipe_graph = _build()


def init_recipe_graph(checkpointer: Any) -> None:
    """应用启动时换成落库的检查点，重启后同一 thread_id 仍能接上历史。"""
    global recipe_graph
    recipe_graph = _build(checkpointer)


def _recipes_to_text(data: dict[str, Any], meal_type: str) -> str:
    """把结构化菜谱转成与提示词一致的纯文本，用于降级展示。"""
    lines = [
        "推荐配餐：",
        f"餐次：{meal_type}",
        "以下是推荐的居家菜品，可通过【任意门】按钮复制名称，前往各平台 App 观看视频或图文做法。",
    ]
    for index, recipe in enumerate(data.get("recipes", []), start=1):
        steps = "；".join(recipe.get("steps", []))
        lines.append(f"菜品{index}：{recipe.get('name', '')}")
        lines.append(f"做法及耗时：{steps}。；总耗时{recipe.get('time_min', 0)}分钟")
    if data.get("tip"):
        lines.append(f"小提示：{data['tip']}")
    return "\n".join(lines)


async def stream_recipes(
    meal_type: str,
    people_count: int,
    ingredients: str = "",
    skill: str = "",
    followup: str = "",
    thread_id: str = "",
) -> Any:
    """按图执行并产出 SSE 事件：节点完成推 stage，模型 token 推 delta。

    thread_id 相同即同一段对话：第二句起只需传 followup，前文由 checkpointer 带过来。
    """
    config = trace_config("recipe_graph")
    config["configurable"] = {"thread_id": thread_id or uuid4().hex}
    state: RecipeState = {
        "meal_type": meal_type,
        "people": people_count,
        "ingredients": ingredients,
        "skill": skill,
        "messages": [HumanMessage(followup or f"帮我推荐{meal_type}菜单，{people_count}人用餐。")],
    }
    try:
        composing = False
        async for mode, payload in recipe_graph.astream(
            state, stream_mode=["updates", "messages"], config=config
        ):
            if mode == "updates":
                for node in payload:
                    name = STAGE_NAMES.get(node)
                    if name:
                        yield stage_event(name)
            else:
                chunk, _metadata = payload
                text = chunk.text
                if not text:
                    continue
                # 第一个 token 到达时才推「整理和编写」——此前模型确实还没开始写
                if not composing:
                    composing = True
                    yield stage_event("整理和编写")
                yield delta_event(text)
    except Exception:  # noqa: BLE001
        yield delta_event(_recipes_to_text(mock_recipes(meal_type), meal_type))
    yield done_event()
