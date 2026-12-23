"""厨房助手业务：LLM 编排 + 失败降级。

流式版本（stream_*）把「查历史 → 算缺口 → 检索指南 → 生成」拆成真实阶段：
每个 stage 事件对应一次真执行，前端不再靠定时器假装进度。
提示词常量与内联 prompt 保持原样。
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from typing import Any

from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.common.sse import delta_event, result_event, stage_event
from app.domain.nutrition import GUIDE
from app.infra.db import session_scope
from app.llm.json import invoke_structured, invoke_vision_json, parse_json, stream_text
from app.modules.additive import get_default_repo
from app.modules.fridge.service import FridgeService
from app.modules.kitchen.label_flow import run_label_check
from app.modules.kitchen.recipe_flow import (
    RecipeContext,
    build_recipe_context,
    guide_text,
    recent_item_names,
    stream_recipes,
    suggest_recipes_sync,
)
from app.modules.kitchen.schemas import CookingStepsOut, DishReplaceOut
from app.modules.nutrition.service import NutritionService

# 盲盒题库：本地静态池，随机抽题不依赖模型
_BLIND_BOX_POOL = [
    {"name": "番茄牛腩", "emoji": "🍅"},
    {"name": "香菇滑鸡", "emoji": "🍄"},
    {"name": "清蒸鲈鱼", "emoji": "🐟"},
    {"name": "麻婆豆腐", "emoji": "🌶️"},
    {"name": "虾仁蒸蛋", "emoji": "🥚"},
    {"name": "蒜蓉油麦菜", "emoji": "🥬"},
    {"name": "山药排骨汤", "emoji": "🍲"},
    {"name": "玉米胡萝卜炖排骨", "emoji": "🌽"},
]

# 烹饪流程专科提示词
_COOKING_RULES = (
    "你是专业厨师，生成清晰可跟做的分步烹饪流程，每步简短口语化。"
    "字段：dish、prep、steps[{text,minutes,tip}]、total_minutes。"
)

# 换一换专科提示词：拼接通用膳食指南 GUIDE，并限制不能与原菜或同餐已有菜重名
_REPLACE_RULES = (
    "你是营养师和厨师。" + GUIDE
    + "只换一道菜：同一餐次下给一个替代菜，不能和原菜或已有菜品重名。"
    + "字段：name、ingredients、amount、reason、time_min、calories、steps。"
)


def _stream_json(system: str, user: str, fallback: dict[str, Any]) -> Iterator[dict[str, Any]]:
    # shortcut: SSE 边生成边展示需要 token 流；structured_output 通常整包返回，故仍用文本流 + parse_json
    buffer = ""
    try:
        for piece in stream_text(system, user):
            buffer += piece
            yield delta_event(piece)
        data = parse_json(buffer)
    except Exception:  # noqa: BLE001
        # 生成中断或 JSON 解析失败时推送提示并回落到示例结果，前端仍收得到 result 事件
        yield delta_event("（生成中断，已切换示例结果）")
        data = fallback
    yield result_event(data)


class KitchenService:
    def __init__(self, session: Session | None = None) -> None:
        self.session = session

    def suggest_recipes(self, meal_type: str, people_count: int, user_id: int) -> dict[str, Any]:
        """与 SSE 共用 recipe_flow 入口。"""
        if self.session is None:
            raise AppException("缺少数据库会话", code=50000, status_code=500)
        ctx = build_recipe_context(self.session, user_id, meal_type=meal_type)
        return suggest_recipes_sync(user_id, meal_type, people_count, ctx=ctx)

    def clear_stock_recipes(self, user_id: int) -> dict[str, Any]:
        """临期食材名交给统一菜谱入口；编排在 kitchen，fridge 只提供库存数据。"""
        if self.session is None:
            raise AppException("缺少数据库会话", code=50000, status_code=500)
        items = FridgeService(self.session).list_with_expiry(user_id=user_id)["items"]
        # 只取食材类且状态为过期/临期/快临期，排除剩菜
        urgent = [
            i["name"]
            for i in items
            if i.get("item_type", "ingredient") == "ingredient"
            and i["state"] in ("expired", "expiring", "soon")
        ]
        if not urgent:
            # 没有临期食材时直接返回空结果，不调用模型
            return {
                "recipes": [],
                "tip": "冰箱里暂时没有临期食材，继续保持！",
                "source": "empty",
                "text": "",
            }
        ingredients = "、".join(urgent)
        ctx = build_recipe_context(
            self.session, user_id, meal_type="dinner", ingredients=ingredients
        )
        # 清库存固定按晚餐 2 人 2 道菜生成
        data = suggest_recipes_sync(
            user_id=user_id,
            meal_type="dinner",
            people_count=2,
            ingredients=ingredients,
            dishes=2,
            ctx=ctx,
        )
        return {**data, "urgent": urgent}

    @staticmethod
    async def stream_recipes(
        user_id: int,
        meal_type: str,
        people_count: int,
        ingredients: str = "",
        skill: str = "",
        followup: str = "",
        thread_id: str = "",
        mode: str = "eat",
        dishes: int = 3,
    ) -> AsyncIterator[dict[str, Any]]:
        """SSE 入口：组装上下文后走 recipe_flow。"""
        # cook 模式不需要查冰箱和历史，直接把用户手上的食材当上下文
        if mode == "cook":
            ctx = RecipeContext(fridge_text=ingredients or "（用户没指定，按家常菜搭配）")
        else:
            with session_scope() as session:
                ctx = build_recipe_context(
                    session, user_id, meal_type=meal_type, ingredients=ingredients
                )
        async for event in stream_recipes(
            user_id,
            meal_type,
            people_count,
            ingredients,
            skill,
            followup,
            thread_id,
            mode,
            dishes,
            ctx=ctx,
        ):
            yield event

    def replace_dish(
        self,
        dish_name: str,
        meal_type: str,
        ingredients: str = "",
        avoid: list[str] | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """单道菜换一换：一次结构化调用，返回替换后的那道菜。"""
        # avoid 传同餐已有菜名，提示词据此避免重样
        user = (
            f"原菜：{dish_name}（食材：{ingredients or '未提供'}）\n"
            f"餐次：{meal_type}\n"
            f"已有菜品（不要重复）：{'、'.join(avoid or []) or '无'}\n"
            f"换菜要求：{reason or '换个口味'}"
        )
        return invoke_structured(
            DishReplaceOut,
            _REPLACE_RULES,
            user,
            feature="kitchen_replace",
            run_name="kitchen.replace_dish",
        ).model_dump()

    def stream_cooking_steps(
        self, dish_name: str, ingredients: str, user_id: int
    ) -> Iterator[dict[str, Any]]:
        """烹饪流程：modules 查库拼上下文 → 流式生成步骤。"""
        # 每个 stage 事件都对应一次真实的查库/检索，前端据此展示真实进度
        with session_scope() as session:
            yield stage_event("收集整理食材信息")
            stock = FridgeService(session).recipe_stock_text(user_id)

            yield stage_event("评估人数和场景需要")
            recent = recent_item_names(session, user_id, 7)

            yield stage_event("分析营养和口味")
            gaps = NutritionService(session).gap_labels(user_id)

            yield stage_event("根据厨艺选菜")
            cookable = [name for name, _ in Counter(recent).most_common(5)]

            yield stage_event("制作菜谱")
            guide = guide_text(f"{dish_name} 少油少盐 烹饪")

        # 用户没给食材时回落冰箱库存文本；其余上下文作为背景补充
        user = (
            f"教我做「{dish_name}」。现有食材：{ingredients or stock}。"
            f"家里常备：{'、'.join(cookable) or '暂无记录'}。"
            f"今天还缺：{'、'.join(gaps) or '基本达标'}。\n\n膳食指南参考：\n{guide}"
        )
        # 生成失败时的静态示例步骤，保证 SSE 仍以 result 事件收尾
        fallback = {
            "dish": dish_name,
            "prep": ["食材洗净切好", "备好调味料"],
            "steps": [
                {"text": "热锅少油，下食材翻炒", "minutes": 5, "tip": "少油少盐"},
                {"text": "调味出锅", "minutes": 2, "tip": "出锅前尝咸淡"},
            ],
            "total_minutes": 15,
        }
        yield from _stream_json(_COOKING_RULES, user, fallback)
        yield stage_event("交给饭搭子，即将呈现")

    def check_menu(self, image_bytes: bytes) -> dict[str, Any]:
        """拍菜单 → 评估菜品、推荐搭配。"""
        try:
            return invoke_vision_json(
                "你是点餐营养顾问。" + GUIDE
                + "用户上传了菜单照片，评估菜品健康度并给出搭配建议。只输出 JSON："
                + '{"dishes": [{"name": "...", "recommend": true, "reason": "..."}], '
                + '"pairing": "推荐搭配方案", "warning": "需要避开的"}',
                "评估这份菜单：哪些推荐点、哪些要避开、怎么搭配更均衡。",
                image_bytes,
            )
        except Exception as exc:  # noqa: BLE001
            raise AppException(f"点菜评估失败：{exc}", code=50000, status_code=500) from exc

    def cooking_steps(self, dish_name: str, ingredients: str) -> dict[str, Any]:
        """分步烹饪流程。"""
        try:
            return invoke_structured(
                CookingStepsOut,
                _COOKING_RULES,
                f"教我做「{dish_name}」。现有食材：{ingredients or '不限'}。",
                feature="kitchen_cook",
                run_name="kitchen.cooking_steps",
            ).model_dump()
        except Exception as exc:  # noqa: BLE001
            raise AppException(f"烹饪流程生成失败：{exc}", code=50000, status_code=500) from exc

    def check_label(
        self,
        image_bytes: bytes,
        user_allergens: list[str] | None = None,
        user_avoid: list[str] | None = None,
    ) -> dict[str, Any]:
        """拍配料表/营养成分表 → 5 节点安全工作流（含过敏原硬拦截）。"""
        try:
            # 把用户过敏原/忌口与内存添加剂词典一并交给标签检查流程
            return run_label_check(
                image_bytes,
                user_allergens=user_allergens or [],
                user_avoid=user_avoid or [],
                additive_repo=get_default_repo(),
            )
        except Exception as exc:  # noqa: BLE001
            raise AppException(f"配料解读失败：{exc}", code=50000, status_code=500) from exc

    @staticmethod
    def blind_box() -> dict[str, Any]:
        """随机抽一道菜（本地生成，不依赖外部模型，毫秒级返回）。"""
        pick = random.choice(_BLIND_BOX_POOL)
        return {
            "name": pick["name"],
            "emoji": pick["emoji"],
            # 稀有度纯属趣味效果，与菜品本身无关
            "rarity": random.choice(["N", "R", "SR", "SSR"]),
            "reason": f"恭喜抽中「{pick['name']}」！均衡膳食的好选择～",
            "calories": 300,
            "ingredients": [{"name": pick["name"], "amount": "适量"}],
            "steps": ["备料洗净", "按家常做法烹制", "调味出锅"],
            "nutrition_tip": "荤素搭配，记得配一份蔬菜和主食。",
        }
