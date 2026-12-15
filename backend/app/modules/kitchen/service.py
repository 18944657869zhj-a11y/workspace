"""厨房助手业务：LLM 编排 + 失败降级。

流式版本（stream_*）把「查历史 → 算缺口 → 检索指南 → 生成」拆成真实阶段：
每个 stage 事件对应一次真执行，前端不再靠定时器假装进度。
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterator
from typing import Any

from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.common.sse import delta_event, result_event, stage_event
from app.domain.nutrition import GUIDE, mock_recipes
from app.graphs.context import fridge_stock, guide_context, recent_item_names, today_gaps
from app.llm.json import invoke_json, invoke_vision_json, parse_json, stream_text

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

# 非流式端点仍要结构化数据（供脚本与后续接口复用），流式端点见 app/graphs/recipe.py
_JSON_RECIPE_RULES = (
    "你是营养师和厨师。" + GUIDE
    + "写 2-3 道家常菜，优先使用冰箱现有食材。只输出 JSON："
    + '{"recipes": [{"name": "...", "calories": 0, "time_min": 0, "difficulty": "...", '
    + '"ingredients": [{"name": "...", "amount": "..."}], "steps": ["..."]}], "tip": "一句营养建议"}'
)

_COOKING_RULES = (    "你是专业厨师，生成清晰可跟做的分步烹饪流程，每步简短口语化。只输出 JSON："
    + '{"dish": "...", "prep": ["备料..."], "steps": [{"text": "...", "minutes": 0, "tip": "..."}], '
    + '"total_minutes": 0}'
)


def _stream_json(system: str, user: str, fallback: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """流式产出：先逐块发 delta，再发完整结果；解析失败退回兜底数据。"""
    buffer = ""
    try:
        for piece in stream_text(system, user):
            buffer += piece
            yield delta_event(piece)
        data = parse_json(buffer)
    except Exception:  # noqa: BLE001
        yield delta_event("（生成中断，已切换示例结果）")
        data = fallback
    yield result_event(data)


class KitchenService:
    def __init__(self, session: Session | None = None) -> None:
        self.session = session

    def suggest_recipes(self, meal_type: str, people_count: int) -> dict[str, Any]:
        """按餐次/人数生成菜谱，优先使用冰箱现有食材；AI 失败降级示例菜谱。"""
        stock = fridge_stock()
        try:
            return invoke_json(
                _JSON_RECIPE_RULES,
                f"餐次：{meal_type}，人数：{people_count}。冰箱现有食材：{stock}。",
            )
        except Exception:  # noqa: BLE001
            return mock_recipes(meal_type)

    def stream_cooking_steps(self, dish_name: str, ingredients: str) -> Iterator[dict[str, Any]]:
        """烹饪流程：真查库存与历史 → 真检索做法提示 → 流式生成步骤。"""
        yield stage_event("收集整理食材信息")
        stock = fridge_stock()

        yield stage_event("评估人数和场景需要")
        recent = recent_item_names(7)

        yield stage_event("分析营养和口味")
        gaps = today_gaps()

        yield stage_event("根据厨艺选菜")
        cookable = [name for name, _ in Counter(recent).most_common(5)]

        yield stage_event("制作菜谱")
        guide = guide_context(f"{dish_name} 少油少盐 烹饪")
        user = (
            f"教我做「{dish_name}」。现有食材：{ingredients or stock}。"
            f"家里常备：{'、'.join(cookable) or '暂无记录'}。"
            f"今天还缺：{'、'.join(gaps) or '基本达标'}。\n\n膳食指南参考：\n{guide}"
        )
        # 烹饪步骤没有天然兜底数据，失败时给一份通用流程
        fallback = {
            "dish": dish_name,
            "prep": ["食材洗净切好", "备好调味料"],
            "steps": [{"text": "热锅少油，下食材翻炒", "minutes": 5, "tip": "少油少盐"},
                      {"text": "调味出锅", "minutes": 2, "tip": "出锅前尝咸淡"}],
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
            return invoke_json(
                _COOKING_RULES,
                f"教我做「{dish_name}」。现有食材：{ingredients or '不限'}。",
            )
        except Exception as exc:  # noqa: BLE001
            raise AppException(f"烹饪流程生成失败：{exc}", code=50000, status_code=500) from exc

    def check_label(
        self,
        image_bytes: bytes,
        user_allergens: list[str] | None = None,
        user_avoid: list[str] | None = None,
    ) -> dict[str, Any]:
        """拍配料表/营养成分表 → 5 节点安全工作流（含过敏原硬拦截）。"""
        from app.workflows.label_flow import run_label_check

        try:
            return run_label_check(
                image_bytes,
                user_allergens=user_allergens or [],
                user_avoid=user_avoid or [],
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
            "rarity": random.choice(["N", "R", "SR", "SSR"]),
            "reason": f"恭喜抽中「{pick['name']}」！均衡膳食的好选择～",
            "calories": 300,
            "ingredients": [{"name": pick["name"], "amount": "适量"}],
            "steps": ["备料洗净", "按家常做法烹制", "调味出锅"],
            "nutrition_tip": "荤素搭配，记得配一份蔬菜和主食。",
        }
