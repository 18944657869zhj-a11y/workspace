"""厨房工具：菜谱事实、换菜上下文、烹饪片段、清库存、盲盒。

这些工具只负责取数/检索（返回 JSON 事实或指南片段），不生成菜谱正文、不落库；
生成与表述交给助手编排层，便于控制忌口过滤与引用来源。
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from app.infra.db import SessionProvider, open_session
from app.modules.fridge.service import FridgeService
from app.modules.kitchen.recipe_flow import build_recipe_context, guide_text
from app.modules.kitchen.service import KitchenService
from app.modules.assistant.memory_ops import profile_with_live_avoids
from app.modules.profile.service import ProfileService
from app.tools.common import json_tool


def kitchen_tools(provider: SessionProvider, user_id: int) -> list[BaseTool]:
    @tool
    def suggest_recipes(meal_type: str = "dinner", people_count: int = 2) -> str:
        """汇总冰箱、缺口和指南片段，不生成菜谱正文。"""
        # 只拼装上下文事实；people_count 原样回传，供编排层按人数调整文案
        with open_session(provider) as session:
            ctx = build_recipe_context(session, user_id, meal_type=meal_type)
        return json_tool(
            {
                "meal_type": meal_type,
                "people_count": people_count,
                "fridge_text": ctx.fridge_text,
                "recent_names": ctx.recent_names,
                "favorite_names": ctx.favorite_names,
                "gaps": ctx.gaps,
                "guide": ctx.guide,
            }
        )

    @tool
    def replace_dish(dish_name: str, meal_type: str = "dinner", reason: str = "换个口味") -> str:
        """返回换菜所需的原菜、忌口和原因，不生成替换菜。"""
        # 合并过敏原与忌口作为换菜硬约束，避免模型推荐不可吃食材
        with open_session(provider) as session:
            profile = profile_with_live_avoids(session, user_id, ProfileService(session).get_profile(user_id))
        avoid = [*(profile.get("allergens") or []), *(profile.get("avoid_foods") or [])]
        return json_tool(
            {
                "dish_name": dish_name,
                "meal_type": meal_type,
                "avoid": avoid,
                "reason": reason,
            }
        )

    @tool
    def cooking_steps(dish_name: str, ingredients: str = "") -> str:
        """检索烹饪相关指南片段，不生成步骤正文。"""
        return json_tool(
            {
                "dish_name": dish_name,
                "ingredients": ingredients,
                "guide": guide_text(f"{dish_name} 少油少盐 烹饪"),
            }
        )

    @tool
    def clear_stock_recipes() -> str:
        """列出临期食材和对应指南片段，不生成清库存菜谱。"""
        with open_session(provider) as session:
            items = FridgeService(session).list_with_expiry(user_id=user_id)["items"]
            # 只取食材类且状态为过期/临期/快临期的条目，排除成品菜等非食材项
            urgent = [
                i["name"]
                for i in items
                if i.get("item_type", "ingredient") == "ingredient"
                and i["state"] in ("expired", "expiring", "soon")
            ]
            ingredients = "、".join(urgent)
            # 没有临期食材时不构造上下文，直接返回空结果
            ctx = (
                build_recipe_context(session, user_id, meal_type="dinner", ingredients=ingredients)
                if urgent
                else None
            )
        return json_tool(
            {
                "urgent": urgent,
                "fridge_text": ctx.fridge_text if ctx else "",
                "gaps": ctx.gaps if ctx else [],
                "guide": ctx.guide if ctx else "",
            }
        )

    @tool
    def blind_box() -> str:
        """随机抽一道菜，不落库。"""
        return json_tool(KitchenService.blind_box())

    return [suggest_recipes, replace_dish, cooking_steps, clear_stock_recipes, blind_box]
