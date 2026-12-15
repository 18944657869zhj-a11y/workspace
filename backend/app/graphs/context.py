"""生成类功能共用的真实上下文。

菜谱推荐、营养建议、知识问答在调模型前都需要这些事实，
集中在这里，避免各模块各抄一份。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from app.domain.nutrition import GUIDE
from app.infra.db import session_scope
from app.modules.fridge.service import FridgeService
from app.modules.meals.repository import MealRepository
from app.modules.nutrition.service import LABELS, NutritionService
from app.rag import search


def recent_item_names(days: int = 3) -> list[str]:
    """最近 N 天（含今天）吃过的食材名，用于口味偏好与避免重样。"""
    with session_scope() as session:
        repo = MealRepository(session)
        today = date.today()
        return [
            row.name
            for offset in range(days)
            for row in repo.list_items_by_date(today - timedelta(days=offset))
        ]


def favorites(days: int = 3, limit: int = 3) -> list[str]:
    """近期高频食材，代表口味偏好。"""
    return [name for name, _ in Counter(recent_item_names(days)).most_common(limit)]


def today_gaps() -> list[str]:
    """当天摄入对照目标，返回未达 80% 的项目中文名。"""
    with session_scope() as session:
        summary = NutritionService(session).today_summary()
    return [LABELS[key] for key, pct in summary["achievement"].items() if pct < 80]


def fridge_stock() -> str:
    with session_scope() as session:
        return "、".join(FridgeService(session).names()) or "（冰箱空）"


def guide_context(query: str, top_k: int = 3) -> str:
    """检索膳食指南当参考；向量库不可用时退回口号，不能因为 Milvus 挂了就不给结果。"""
    try:
        hits = search(query, top_k=top_k)
    except Exception:  # noqa: BLE001
        return GUIDE
    return "\n".join(f"- {hit.section}：{hit.text[:120]}" for hit in hits) or GUIDE
