"""写入动作名与确认卡文案。专科工厂和写流程都从这里取，避免互相绕。"""

# 本文件是写链路的共享契约：工具注册、模型抽取白名单、确认卡和最终落库都使用相同动作名。
# 会弹确认卡、确认前不落库的写工具名
# 不在此元组中的动作不会被当作受守卫写入；新增动作必须同时接通准备、校验和提交阶段。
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

# 确认卡上给用户看的动作说明
# 文案只负责展示，后端授权与执行仍按动作 name 判断，不能依赖中文标签路由。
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
