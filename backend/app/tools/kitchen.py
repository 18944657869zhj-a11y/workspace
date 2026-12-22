"""厨房工具：菜谱事实、换菜上下文、烹饪片段、清库存、盲盒。"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.modules.fridge.service import FridgeService
from app.modules.kitchen.recipe_flow import build_recipe_context, guide_text
from app.modules.kitchen.service import KitchenService
from app.modules.profile.service import ProfileService
from app.tools.common import json_tool


def kitchen_tools(session: Session, user_id: int) -> list[BaseTool]:
    @tool
    def suggest_recipes(meal_type: str = "dinner", people_count: int = 2) -> str:
        """汇总冰箱、缺口和指南片段，不生成菜谱正文。"""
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
        profile = ProfileService(session).get_profile(user_id)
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
        items = FridgeService(session).list_with_expiry(user_id=user_id)["items"]
        urgent = [
            i["name"]
            for i in items
            if i.get("item_type", "ingredient") == "ingredient"
            and i["state"] in ("expired", "expiring", "soon")
        ]
        ingredients = "、".join(urgent)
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
