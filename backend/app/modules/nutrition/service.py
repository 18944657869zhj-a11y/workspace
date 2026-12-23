"""营养汇总业务：动态目标聚合 → 趋势统计 → 营养周报与膳食建议。

目标从用户档案动态读取，未登录时回落 _DEFAULT_TARGET；达成率、均衡指数、食材多样性
均为纯计算，建议与周报则检索指南片段后调 LLM，失败时周报降级为规则汇总。
提示词常量保持原样。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.domain.models import NutritionFacts
from app.domain.nutrition import balance_score
from app.infra.tables import WeeklyReport as WeeklyReportRow
from app.llm.json import invoke_structured
from app.modules.meals.repository import MealRepository
from app.modules.nutrition.schemas import AdviceOut, WeeklyReportOut
from app.modules.profile.service import ProfileService
from app.rag import search, valid_refs

# 无档案目标时的默认每日营养目标
_DEFAULT_TARGET = {"calories": 2000, "protein_g": 60, "fat_g": 50, "carbs_g": 280, "fiber_g": 25}
# 每日 / 每周食材多样性目标（去重菜名数）
_VARIETY_TARGET = 12
_WEEKLY_VARIETY_TARGET = 25

# 营养素键到中文名的映射，供缺口标签与超标/不足提示使用
LABELS = {
    "calories": "能量",
    "protein_g": "蛋白质",
    "fat_g": "脂肪",
    "carbs_g": "碳水化合物",
    "fiber_g": "膳食纤维",
}


class NutritionService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.meals = MealRepository(session)

    def _user_target(self, user_id: int | None) -> dict[str, int]:
        # 有用户时以档案每日目标为准，只取 _DEFAULT_TARGET 里约定的五个键
        if user_id is None:
            return dict(_DEFAULT_TARGET)
        dt = ProfileService(self.session).get_profile(user_id)["daily_targets"]
        return {k: int(dt[k]) for k in _DEFAULT_TARGET}

    def _summary_for_date(self, day: date, user_id: int | None, target: dict[str, int]) -> dict[str, Any]:
        # 跨餐次拉平当天所有未删除明细，再按营养素求和
        items = [
            {
                "name": row.name,
                "category": row.category,
                "calories": row.calories,
                "protein_g": row.protein_g,
                "fat_g": row.fat_g,
                "carbs_g": row.carbs_g,
                "fiber_g": row.fiber_g,
            }
            for row in self.meals.list_items_by_date(day, user_id=user_id)
        ]
        actual = {k: round(sum(it[k] for it in items), 1) for k in _DEFAULT_TARGET}
        # 达成率 = 实际 / 目标 * 100，目标为 0 时防除零置 0
        achievement = {
            k: round(actual[k] / target[k] * 100) if target[k] > 0 else 0
            for k in _DEFAULT_TARGET
        }
        names = {it["name"] for it in items}
        variety = {
            "current": len(names),
            "target": _VARIETY_TARGET,
            "percent": round(len(names) / _VARIETY_TARGET * 100),
        }
        return {
            "date": day.isoformat(),
            "actual": actual,
            "target": target,
            "achievement": achievement,
            "balance_score": balance_score(NutritionFacts(**actual)),
            # 幸福指数随记录条数递增，上限 10；无记录时给 0
            "happiness_index": round(min(10, 5 + len(items) * 0.5), 1) if items else 0.0,
            "ingredient_variety": variety,
            "item_count": len(items),
        }

    def today_summary(self, user_id: int | None = None) -> dict[str, Any]:
        target = self._user_target(user_id)
        return self._summary_for_date(date.today(), user_id, target)

    def gap_labels(self, user_id: int) -> list[str]:
        """今日未达 80% 的营养素中文名，供菜谱提示词使用。"""
        summary = self.today_summary(user_id=user_id)
        return [LABELS[key] for key, pct in summary["achievement"].items() if pct < 80]

    def trend(self, user_id: int, days: int = 7) -> dict[str, Any]:
        # days 夹到 1~30，避免一次聚合并返回过多天
        days = max(1, min(days, 30))
        target = self._user_target(user_id)
        end = date.today()
        start = end - timedelta(days=days - 1)
        meal_rows = self.meals.list_range(start, end, user_id=user_id)

        # 先按天建空桶，保证没有记录的日期也有一个 0 值点，前端折线不断档
        by_day: dict[str, list[Any]] = {(start + timedelta(days=i)).isoformat(): [] for i in range(days)}
        meal_count_by_day: dict[str, int] = {d: 0 for d in by_day}
        for m in meal_rows:
            d_key = m.meal_date.isoformat()
            if d_key in by_day:
                meal_count_by_day[d_key] += 1
                by_day[d_key].extend(it for it in m.items if not it.is_deleted)

        points: list[dict[str, Any]] = []
        all_names: set[str] = set()
        for d_key, items in by_day.items():
            actual = {k: round(sum(getattr(it, k) for it in items), 1) for k in _DEFAULT_TARGET}
            for it in items:
                all_names.add(it.name)
            points.append({
                "date": d_key,
                # 简短横轴标签：MM/DD 且去掉前导零
                "label": d_key[5:].replace("-", "/").lstrip("0").replace("/0", "/"),
                "calories": round(actual["calories"]),
                "protein_g": actual["protein_g"],
                "fat_g": actual["fat_g"],
                "carbs_g": actual["carbs_g"],
                "fiber_g": actual["fiber_g"],
                "balance_score": balance_score(NutritionFacts(**actual)),
                "happiness_index": round(min(10, 5 + len(items) * 0.5), 1) if items else 0.0,
                "meal_count": meal_count_by_day[d_key],
            })

        return {
            "days": days,
            "target": target,
            "total_meals": sum(meal_count_by_day.values()),
            "weekly_variety": {
                "current": len(all_names),
                "target": _WEEKLY_VARIETY_TARGET,
                "percent": round(len(all_names) / _WEEKLY_VARIETY_TARGET * 100),
            },
            "points": points,
        }

    def save_weekly_report(self, user_id: int, start_d: date, end_d: date, report: dict[str, Any]) -> None:
        # 报告以 JSON 文本整包存库，调用方负责 session 提交
        self.session.add(
            WeeklyReportRow(
                user_id=user_id,
                start_date=start_d,
                end_date=end_d,
                report_json=json.dumps(report, ensure_ascii=False),
            )
        )


# 膳食建议专科提示词
_ADVICE_SYSTEM = (
    "你是营养师，依据《中国居民膳食指南（2022）》给用户当天饮食提改进建议。"
    "先点出最需要补的 1~2 项，再给具体到食物和份量的下一餐建议；资料里没有的数据不要编。"
    "用简体中文口语化，200 字以内。输出 advice 正文（引用标 [1][2]）与 used 序号列表。"
)


def advice_facts(summary: dict[str, Any]) -> dict[str, Any]:
    """当天摄入 + 指南检索片段，不生成建议正文。助手预取走这里。"""
    achievement = summary["achievement"]
    # 缺口按达成率 <80% 判定，用中文标签拼检索词；无缺口时检索平衡膳食
    gaps = [key for key, pct in achievement.items() if pct < 80]
    query = "补充 " + "、".join(LABELS[key] for key in gaps) if gaps else "平衡膳食 三餐搭配"

    try:
        hits = search(query, top_k=3)
    except Exception as exc:  # noqa: BLE001
        raise AppException(
            f"知识库检索失败（Milvus 是否已启动？）：{exc}", code=50300, status_code=503
        ) from exc

    return {
        "date": summary["date"],
        "achievement": achievement,
        "gaps": gaps,
        "summary": summary,
        "sources": [
            {
                "ref": ref,
                "source": hit.source,
                "section": hit.section,
                "snippet": hit.text,
                "score": hit.score,
            }
            for ref, hit in enumerate(hits, start=1)
        ],
    }


def build_advice(summary: dict[str, Any]) -> dict[str, Any]:
    """当天摄入 + 指南检索 → 改进建议（纯函数，不占数据库连接）。"""
    facts = advice_facts(summary)
    hits = facts["sources"]
    context = "\n\n".join(
        f"[{item['ref']}] 《{item['source']}》· {item['section']}\n{item['snippet']}"
        for item in hits
    )
    intake = "，".join(
        f"{LABELS[key]} {summary['actual'][key]:.0f}/{summary['target'][key]}" for key in LABELS
    )
    try:
        data = invoke_structured(
            AdviceOut,
            _ADVICE_SYSTEM,
            f"今日摄入（能量 kcal，其余 g）：{intake}。"
            f"食材种类 {summary['ingredient_variety']['current']} 种，"
            f"目标 {summary['ingredient_variety']['target']} 种。\n\n资料片段：\n{context}",
            feature="nutrition_advice",
            run_name="nutrition.advice",
        )
    except Exception as exc:  # noqa: BLE001
        raise AppException(f"建议生成失败：{exc}", code=50000, status_code=500) from exc

    advice = str(data.advice or "").strip()
    if not advice:
        raise AppException("模型没有返回有效建议，请重试", code=50000, status_code=500)

    # 只回填模型实际引用的片段，valid_refs 过滤越界序号
    return {
        "date": summary["date"],
        "achievement": facts["achievement"],
        "advice": advice,
        "sources": [item for item in hits if item["ref"] in set(valid_refs(data.used, len(hits)))],
    }


def build_weekly_report(trend_data: dict[str, Any]) -> dict[str, Any]:
    """根据近 7 天趋势生成结构化营养周报；LLM 不可用时降级为规则汇总。"""
    points = trend_data["points"]
    # 只统计有餐食记录的活跃天，避免空天拉低日均
    active_days = [p for p in points if p["meal_count"] > 0]
    target = trend_data["target"]

    if not active_days:
        return {
            "active_days": 0,
            "total_meals": 0,
            "avg_calories": 0,
            "avg_balance_score": 0.0,
            "weekly_variety": trend_data["weekly_variety"],
            "over_items": [],
            "under_items": [],
            "summary": "近 7 天暂无餐食记录，先去首页记一餐，开启本周营养追踪吧！",
            "next_week_tips": ["每天至少记录 1~2 餐，积累一周数据即可生成精准复盘。"],
        }

    n = len(active_days)
    avg = {k: round(sum(p[k] for p in active_days) / n, 1) for k in _DEFAULT_TARGET}
    avg_balance = round(sum(p["balance_score"] for p in active_days) / n, 1)

    # 超标 >115% 目标、不足 <80% 目标，均按活跃天均值判定
    over_items = [LABELS[k] for k in _DEFAULT_TARGET if target[k] > 0 and avg[k] / target[k] > 1.15]
    under_items = [LABELS[k] for k in _DEFAULT_TARGET if target[k] > 0 and avg[k] / target[k] < 0.8]

    summary_text = (
        f"近 7 天共记录 {trend_data['total_meals']} 餐（活跃 {n} 天），"
        f"日均摄入 {avg['calories']:.0f} kcal（目标 {target['calories']} kcal），"
        f"平均均衡指数 {avg_balance} 分，本周已打卡 {trend_data['weekly_variety']['current']}/25 种食材。"
    )
    tips = []
    if under_items:
        tips.append(f"重点补充：{'、'.join(under_items)}（本周日均未达目标 80%）。")
    if over_items:
        tips.append(f"注意控制：{'、'.join(over_items)}（本周日均超出目标 15% 以上）。")
    if trend_data["weekly_variety"]["current"] < _WEEKLY_VARIETY_TARGET:
        tips.append("建议增加深色蔬菜、豆制品和杂粮薯类，冲刺每周 25 种食材目标。")

    try:
        ai = invoke_structured(
            WeeklyReportOut,
            "你是营养周报分析师，依据《中国居民膳食指南（2022）》给出简洁具体的下周饮食调整建议。"
            "输出 summary（100 字内）与 next_week_tips（最多 3 条）。",
            f"本周统计：{summary_text}；超标项：{over_items or '无'}；不足项：{under_items or '无'}。",
            feature="nutrition_weekly",
            run_name="nutrition.weekly_report",
        )
        if ai.summary:
            summary_text = str(ai.summary).strip()
        if ai.next_week_tips:
            tips = [str(x).strip() for x in ai.next_week_tips[:3] if str(x).strip()]
    except Exception:  # noqa: BLE001
        # 模型失败时保留上面的规则文案，周报仍可正常返回
        pass

    return {
        "active_days": n,
        "total_meals": trend_data["total_meals"],
        "avg_calories": round(avg["calories"]),
        "avg_macros": avg,
        "avg_balance_score": avg_balance,
        "weekly_variety": trend_data["weekly_variety"],
        "over_items": over_items,
        "under_items": under_items,
        "summary": summary_text,
        "next_week_tips": tips or ["继续保持规律三餐与多样化搭配！"],
    }
