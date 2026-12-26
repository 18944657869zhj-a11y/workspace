"""用户健康档案服务：档案读写 + Mifflin-St Jeor BMR/TDEE 每日营养目标计算 + Redis 缓存。

get_profile 优先读缓存（10 分钟），miss 时确保档案行存在并动态计算目标后回填；
update_profile / patch_profile 写库后主动清缓存，避免档案变更后读到旧过敏原。
patch_profile 支持整列替换与 _add/_remove 增量两种列表操作。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infra.cache import cache_delete, cache_get, cache_set
from app.infra.tables import User as UserRow
from app.infra.tables import UserProfile as UserProfileRow
from app.modules.profile.schemas import ProfileUpdateIn

# 活动强度 -> TDEE 系数（BMR × 系数）
_ACTIVITY_FACTOR = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
}

# 目标热量调整（kcal）与宏量营养素供能比（蛋白/脂肪/碳水）
# 各目标的安全下限与供能比不同，例如减脂减 400 kcal 并提高蛋白占比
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
    # 性别常数项：男 +5，女 -161
    bmr = base + (5 if gender == "male" else -161)
    factor = _ACTIVITY_FACTOR.get(activity_level, 1.375)
    tdee = bmr * factor

    cfg = _GOAL_CONFIG.get(goal, _GOAL_CONFIG["balanced"])
    # 安全下限：女性不低于 1200 kcal，男性不低于 1500 kcal
    floor_kcal = 1500 if gender == "male" else 1200
    target_kcal = max(floor_kcal, round(tdee + cfg["delta_kcal"]))

    # 三大宏量按供能比折算克数：蛋白/碳水 4 kcal/g，脂肪 9 kcal/g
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
    # 库里过敏原/忌口/偏好以 JSON 数组字符串存储，解析异常一律当空列表
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return [str(x).strip() for x in data if str(x).strip()] if isinstance(data, list) else []
    except Exception:
        return []


def _cache_key(user_id: int) -> str:
    # 按用户隔离档案缓存键
    return f"profile:user:{user_id}"


class ProfileService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_profile(self, user_id: int) -> dict[str, Any]:
        cached = cache_get(_cache_key(user_id))
        # 旧缓存可能还没有 updated_at，记忆中心要展示档案更新时间，缺字段时重新读库。
        if cached is not None and cached.get("updated_at"):
            return cached

        user = self.session.get(UserRow, user_id)
        row = self.session.scalar(
            select(UserProfileRow).where(UserProfileRow.user_id == user_id, UserProfileRow.is_deleted.is_(False))
        )
        # 首次访问时懒创建默认档案行，避免后续更新空指针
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
            # 新注册用户默认 False，前端据此强制进入首次填写引导
            "completed": bool(row.profile_completed),
            "updated_at": row.updated_at.isoformat() if row.updated_at else "",
        }
        # 档案读多写少，缓存 10 分钟；写操作会主动失效
        cache_set(_cache_key(user_id), result, ttl_sec=600)
        return result

    def update_profile(self, user_id: int, payload: ProfileUpdateIn) -> dict[str, Any]:
        # 昵称落在 User 表，其余健康字段落在 UserProfile 表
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
        # 三个列表先去空白再序列化为 JSON 字符串入库
        row.allergens = json.dumps([s.strip() for s in payload.allergens if s.strip()], ensure_ascii=False)
        row.avoid_foods = json.dumps([s.strip() for s in payload.avoid_foods if s.strip()], ensure_ascii=False)
        row.preferences = json.dumps([s.strip() for s in payload.preferences if s.strip()], ensure_ascii=False)
        # 首次保存即视为完成个人信息填写，后续登录不再强制弹出引导
        row.profile_completed = True
        self.session.flush()

        # 先清缓存再回读，保证返回的 daily_targets 是按新档案重算的结果
        cache_delete(_cache_key(user_id))
        return self.get_profile(user_id)

    def patch_profile(self, user_id: int, patch: dict[str, Any]) -> dict[str, Any]:
        """先读当前档案再合并，避免漏字段被默认值覆盖。"""
        current = self.get_profile(user_id)
        # 缺省值兜底，保证转成 ProfileUpdateIn 时字段合法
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
        # 标量字段：None 或空串表示本次不改
        for key in ("nickname", "gender", "age", "height_cm", "weight_kg", "activity_level", "goal"):
            if patch.get(key) not in (None, ""):
                merged[key] = patch[key]
        # 列表字段：整列替换（field）与增删（field_add / field_remove）可组合使用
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
        # 复用整份更新入口，统一做校验、清缓存与目标重算
        return self.update_profile(user_id, ProfileUpdateIn(**merged))
