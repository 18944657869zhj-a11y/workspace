"""用户健康档案服务：档案读写 + Mifflin-St Jeor BMR/TDEE 每日营养目标计算 + Redis 缓存。"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infra.cache import cache_delete, cache_get, cache_set
from app.infra.tables import User as UserRow
from app.infra.tables import UserProfile as UserProfileRow
from app.modules.profile.schemas import ProfileUpdateIn

_ACTIVITY_FACTOR = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
}

# 目标热量调整（kcal）与宏量营养素供能比（蛋白/脂肪/碳水）
_GOAL_CONFIG = {
    "balanced": {"delta_kcal": 0, "ratios": (0.15, 0.30, 0.55), "fiber_g": 25},
    "fat_loss": {"delta_kcal": -400, "ratios": (0.25, 0.25, 0.50), "fiber_g": 28},
    "sugar_control": {"delta_kcal": -150, "ratios": (0.22, 0.30, 0.48), "fiber_g": 30},
    "three_highs": {"delta_kcal": -200, "ratios": (0.20, 0.25, 0.55), "fiber_g": 30},
    "pregnancy": {"delta_kcal": 300, "ratios": (0.18, 0.28, 0.54), "fiber_g": 28},
}


def compute_daily_targets(
    gender: str,
    age: int,
    height_cm: float,
    weight_kg: float,
    activity_level: str,
    goal: str,
) -> dict[str, Any]:
    """依据 Mifflin-St Jeor 公式计算 BMR、TDEE 与每日五大营养素目标。"""
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    bmr = base + (5 if gender == "male" else -161)
    factor = _ACTIVITY_FACTOR.get(activity_level, 1.375)
    tdee = bmr * factor

    cfg = _GOAL_CONFIG.get(goal, _GOAL_CONFIG["balanced"])
    # 安全下限：女性不低于 1200 kcal，男性不低于 1500 kcal
    floor_kcal = 1500 if gender == "male" else 1200
    target_kcal = max(floor_kcal, round(tdee + cfg["delta_kcal"]))

    p_ratio, f_ratio, c_ratio = cfg["ratios"]
    return {
        "bmr": round(bmr),
        "tdee": round(tdee),
        "calories": target_kcal,
        "protein_g": round(target_kcal * p_ratio / 4),
        "fat_g": round(target_kcal * f_ratio / 9),
        "carbs_g": round(target_kcal * c_ratio / 4),
        "fiber_g": cfg["fiber_g"],
    }


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return [str(x).strip() for x in data if str(x).strip()] if isinstance(data, list) else []
    except Exception:
        return []


def _cache_key(user_id: int) -> str:
    return f"profile:user:{user_id}"


class ProfileService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_profile(self, user_id: int) -> dict[str, Any]:
        cached = cache_get(_cache_key(user_id))
        if cached is not None:
            return cached

        user = self.session.get(UserRow, user_id)
        row = self.session.scalar(
            select(UserProfileRow).where(UserProfileRow.user_id == user_id, UserProfileRow.is_deleted.is_(False))
        )
        if row is None:
            row = UserProfileRow(user_id=user_id)
            self.session.add(row)
            self.session.flush()

        targets = compute_daily_targets(
            row.gender, row.age, row.height_cm, row.weight_kg, row.activity_level, row.goal
        )
        result = {
            "user_id": user_id,
            "nickname": user.nickname if user else "膳识家用户",
            "gender": row.gender,
            "age": row.age,
            "height_cm": row.height_cm,
            "weight_kg": row.weight_kg,
            "activity_level": row.activity_level,
            "goal": row.goal,
            "allergens": _parse_json_list(row.allergens),
            "avoid_foods": _parse_json_list(row.avoid_foods),
            "preferences": _parse_json_list(row.preferences),
            "daily_targets": targets,
        }
        cache_set(_cache_key(user_id), result, ttl_sec=600)
        return result

    def update_profile(self, user_id: int, payload: ProfileUpdateIn) -> dict[str, Any]:
        user = self.session.get(UserRow, user_id)
        if user is not None and payload.nickname:
            user.nickname = payload.nickname.strip()

        row = self.session.scalar(
            select(UserProfileRow).where(UserProfileRow.user_id == user_id, UserProfileRow.is_deleted.is_(False))
        )
        if row is None:
            row = UserProfileRow(user_id=user_id)
            self.session.add(row)

        row.gender = payload.gender
        row.age = payload.age
        row.height_cm = payload.height_cm
        row.weight_kg = payload.weight_kg
        row.activity_level = payload.activity_level
        row.goal = payload.goal
        row.allergens = json.dumps([s.strip() for s in payload.allergens if s.strip()], ensure_ascii=False)
        row.avoid_foods = json.dumps([s.strip() for s in payload.avoid_foods if s.strip()], ensure_ascii=False)
        row.preferences = json.dumps([s.strip() for s in payload.preferences if s.strip()], ensure_ascii=False)
        self.session.flush()

        cache_delete(_cache_key(user_id))
        return self.get_profile(user_id)

    def patch_profile(self, user_id: int, patch: dict[str, Any]) -> dict[str, Any]:
        """先读当前档案再合并，避免漏字段被默认值覆盖。"""
        current = self.get_profile(user_id)
        merged = {
            "nickname": current.get("nickname"),
            "gender": current.get("gender") or "female",
            "age": current.get("age") or 28,
            "height_cm": current.get("height_cm") or 165.0,
            "weight_kg": current.get("weight_kg") or 58.0,
            "activity_level": current.get("activity_level") or "light",
            "goal": current.get("goal") or "balanced",
            "allergens": list(current.get("allergens") or []),
            "avoid_foods": list(current.get("avoid_foods") or []),
            "preferences": list(current.get("preferences") or []),
        }
        for key in ("nickname", "gender", "age", "height_cm", "weight_kg", "activity_level", "goal"):
            if patch.get(key) not in (None, ""):
                merged[key] = patch[key]
        for field in ("allergens", "avoid_foods", "preferences"):
            if patch.get(field) is not None:
                merged[field] = [str(x).strip() for x in patch[field] if str(x).strip()]
            for item in patch.get(f"{field}_add") or []:
                token = str(item).strip()
                if token and token not in merged[field]:
                    merged[field].append(token)
            remove = {str(x).strip() for x in (patch.get(f"{field}_remove") or []) if str(x).strip()}
            if remove:
                merged[field] = [x for x in merged[field] if x not in remove]
        return self.update_profile(user_id, ProfileUpdateIn(**merged))
