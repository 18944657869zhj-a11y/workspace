"""写链路共享契约：所有写工具与路由判定共用同一份常量，避免多处重复维护。"""

from __future__ import annotations

# 会弹确认卡、确认前不落库的写工具名；不在此元组中的动作不会被当作受守卫写入。
WRITE_TOOLS = (
    "patch_profile",
    "add_fridge_item",
    "update_fridge_item",
    "delete_fridge_item",
    "log_meal",
    "clone_meal",
    "delete_meal",
    "save_meal_plan",
    "apply_replace_plan_item",
    "save_weekly_report",
)

# 确认卡上给用户看的动作说明；只负责展示，后端授权仍按动作 name 判断。
WRITE_LABELS = {
    "patch_profile": "修改健康档案",
    "add_fridge_item": "向冰箱添加食材",
    "update_fridge_item": "更新冰箱食材",
    "delete_fridge_item": "删除冰箱食材",
    "log_meal": "记录一餐",
    "clone_meal": "复刻一餐",
    "delete_meal": "删除一餐",
    "save_meal_plan": "保存膳食方案",
    "apply_replace_plan_item": "替换方案中的一餐",
    "save_weekly_report": "保存营养周报",
}

# 只有这些意图允许进入写流程与写判定；厨房、指南等专科不在此列。
WRITE_FLOWS = frozenset({"fridge_status", "meals", "profile", "meal_plan", "nutrition"})

# 添加动词抽成片段供意图正则和食材名抽取共用，避免两套关键词口径不一致。
ADD_VERBS = r"加一份|加一个|加个|加份|加点|加一点|添加|加上|放进去|放入|放进|加进去|加进"
