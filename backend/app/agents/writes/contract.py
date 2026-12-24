"""写链路共享契约：所有写工具与路由判定共用同一份常量，避免多处重复维护。"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.domain.fridge import DEFAULT_CATEGORY, DEFAULT_LOCATION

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


class ItemIdArgs(BaseModel):
    # 冰箱更新和删除共用正整数主键约束，页面 seq 或删除件数不能通过该模型冒充 item_id。
    item_id: int = Field(gt=0)


class MealIdArgs(BaseModel):
    # meal_id 定位真实餐次，可选 meal_type 只用于复刻目标餐次。
    meal_id: int = Field(gt=0)
    meal_type: str | None = None


class AddFridgeArgs(BaseModel):
    # 添加卡只需要业务字段，数据库 id 由创建后产生；缺省位置/分类也是可编辑预览值。
    name: str = Field(min_length=1)
    quantity: str = "1"
    location: str = DEFAULT_LOCATION
    category: str = DEFAULT_CATEGORY
    # 与冰箱管家一致：剩菜熟食由 item_type 标记，分类随之固定为「剩菜」
    item_type: Literal["ingredient", "leftover"] = "ingredient"
    expiry_date: str | None = None


class LogMealArgs(BaseModel):
    # foods 在函数内另查空列表，meal_type 缺省午餐与规则抽取默认一致。
    foods: list[dict[str, Any]]
    meal_type: str = "lunch"


# 参数白名单单一来源：校验（validate_write_args）与提交（tool_args）都从这张表取值。
ARG_SCHEMAS: dict[str, type[BaseModel]] = {
    "delete_fridge_item": ItemIdArgs,
    "update_fridge_item": ItemIdArgs,
    "delete_meal": MealIdArgs,
    "clone_meal": MealIdArgs,
    "add_fridge_item": AddFridgeArgs,
    "log_meal": LogMealArgs,
}


def validate_write_args(name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """确认卡编辑后重新校验参数；None 表示拒绝本次写入。"""
    try:
        if name in {"delete_fridge_item", "update_fridge_item"}:
            # int 转换兼容前端数字字符串，Pydantic gt=0 再拒绝空值、零和负数。
            parsed = {**args, "item_id": int(args.get("item_id"))}
            ARG_SCHEMAS[name].model_validate({"item_id": parsed["item_id"]})
            return parsed
        if name in {"delete_meal", "clone_meal"}:
            parsed = {**args, "meal_id": int(args.get("meal_id"))}
            ARG_SCHEMAS[name].model_validate(parsed)
            return parsed
        if name == "add_fridge_item":
            return ARG_SCHEMAS[name].model_validate(args).model_dump()
        if name == "log_meal":
            data = ARG_SCHEMAS[name].model_validate(args)
            # 空食物列表不能生成一条“吃了但没吃任何东西”的账本记录。
            if not data.foods:
                return None
            return data.model_dump()
        if name == "save_meal_plan":
            draft = args.get("draft")
            if isinstance(draft, str):
                draft = json.loads(draft)
            if not (isinstance(draft, dict) and draft.get("days")):
                return None
            return {"draft": draft}
        if name == "apply_replace_plan_item":
            item_id = int(args.get("item_id"))
            draft = args.get("draft")
            if isinstance(draft, str):
                draft = json.loads(draft)
            if item_id <= 0 or not (isinstance(draft, dict) and draft.get("dish_name")):
                return None
            return {"item_id": item_id, "draft": draft}
        # 其它动作保留参数字典，由对应业务工具继续执行自己的字段校验。
        return dict(args)
    except (TypeError, ValueError, ValidationError, json.JSONDecodeError):
        return None


# 提交阶段各动作允许透传给原始业务工具的字段；未列出的动作保留已校验字典。
_TOOL_ARG_FIELDS: dict[str, tuple[str, ...]] = {
    "save_weekly_report": (),
    "delete_fridge_item": ("item_id",),
    "delete_meal": ("meal_id",),
    "clone_meal": ("meal_id", "meal_type"),
    "save_meal_plan": ("draft",),
    "apply_replace_plan_item": ("item_id", "draft"),
}


def tool_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """提交前按动作白名单重建参数，避免确认卡额外字段进入业务工具。"""
    if name not in _TOOL_ARG_FIELDS:
        return dict(args)
    out: dict[str, Any] = {}
    for key in _TOOL_ARG_FIELDS[name]:
        if key not in args:
            continue
        value = args[key]
        if key in {"item_id", "meal_id"}:
            value = int(value)
        elif key == "draft" and isinstance(value, str):
            value = json.loads(value)
        if key == "meal_type" and not value:
            continue
        out[key] = value
    return out
