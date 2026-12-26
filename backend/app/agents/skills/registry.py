"""助手能力注册表：一个 intent 一条 SkillSpec，替代 catalog + query_flow 多处硬编码。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PrefetchStep:
    """声明式预取步骤：工具名 + 固定参数（不再按用户原话做关键词分流）。"""

    tool: str
    args: dict[str, Any]
    key: str = ""  # 写入 facts 的键名；缺省用工具名


@dataclass(frozen=True)
class SkillSpec:
    """一个专科的静态声明：prompt 文件、工具白名单、预取表、固定响应。"""

    intent: str
    prompt_file: str  # prompts/ 下的文件名；固定响应专科为空
    tool_names: tuple[str, ...]
    prefetch: tuple[PrefetchStep, ...] = ()
    fixed_response: str = ""  # refuse_or_handoff / label 走固定响应，不跑模型


def _p(tool: str, args: dict[str, Any] | None = None, key: str = "") -> PrefetchStep:
    return PrefetchStep(tool=tool, args=dict(args or {}), key=key)


SKILLS: tuple[SkillSpec, ...] = (
    SkillSpec(
        "guide",
        "guide.md",
        ("ask_guide", "manage_memory"),
        (_p("ask_guide", key="guide"),),
    ),
    SkillSpec(
        "fridge_status",
        "fridge_status.md",
        (
            "fridge_list",
            "fridge_alerts",
            "get_profile",
            "add_fridge_item",
            "update_fridge_item",
            "delete_fridge_item",
            "manage_memory",
        ),
        (_p("fridge_list"), _p("fridge_alerts"), _p("get_profile", key="profile")),
    ),
    SkillSpec(
        "meals",
        "meals.md",
        (
            "meals_today",
            "meals_history",
            "get_profile",
            "log_meal",
            "clone_meal",
            "delete_meal",
            "manage_memory",
        ),
        (_p("meals_today"), _p("meals_history", {"days": 7}), _p("get_profile", key="profile")),
    ),
    SkillSpec(
        "nutrition",
        "nutrition.md",
        (
            "nutrition_summary",
            "nutrition_trend",
            "nutrition_advice",
            "save_weekly_report",
            "manage_memory",
        ),
        (
            _p("nutrition_summary"),
            _p("nutrition_trend", {"days": 7}),
            _p("nutrition_advice"),
        ),
    ),
    SkillSpec(
        "profile",
        "profile.md",
        ("get_profile", "patch_profile", "manage_memory"),
        (_p("get_profile", key="profile"),),
    ),
    SkillSpec(
        "meal_plan",
        "meal_plan.md",
        (
            "latest_meal_plan",
            "get_profile",
            "preview_meal_plan",
            "save_meal_plan",
            "preview_replace_plan_item",
            "apply_replace_plan_item",
            "manage_memory",
        ),
        (_p("latest_meal_plan"), _p("get_profile", key="profile")),
    ),
    SkillSpec(
        "kitchen",
        "kitchen.md",
        (
            "suggest_recipes",
            "replace_dish",
            "cooking_steps",
            "clear_stock_recipes",
            "blind_box",
            "get_profile",
            "manage_memory",
        ),
        (
            # 原 _load_kitchen 关键词分流改为声明式默认：其余场景由模型按需调工具补查。
            _p("suggest_recipes", {"meal_type": "dinner", "people_count": 2}, key="kitchen"),
            _p("get_profile", key="profile"),
        ),
    ),
    SkillSpec("shiyun", "shiyun.md", ("shiyun_today", "manage_memory"), (_p("shiyun_today", key="shiyun"),)),
    SkillSpec("chitchat", "chitchat.md", ("manage_memory",)),
    SkillSpec("label", "", (), fixed_response="label"),
    SkillSpec("refuse_or_handoff", "", (), fixed_response="refuse_or_handoff"),
)

SKILL_BY_INTENT: dict[str, SkillSpec] = {item.intent: item for item in SKILLS}


_WRITE_TOOL_NAMES = frozenset(
    {
        "add_fridge_item",
        "update_fridge_item",
        "delete_fridge_item",
        "log_meal",
        "clone_meal",
        "delete_meal",
        "patch_profile",
        "preview_meal_plan",
        "save_meal_plan",
        "preview_replace_plan_item",
        "apply_replace_plan_item",
        "save_weekly_report",
    }
)


def tools_for(intent: str, tools: list, *, allow_write: bool = True) -> list:
    """按技能目录取工具。同名工具优先用 guarded 写工具，确认前不会直接落库。"""
    spec = SKILL_BY_INTENT.get(intent)
    # 未注册意图、固定响应和闲聊都没有工具权限，直接返回空集是最小授权默认值。
    if spec is None or not spec.tool_names:
        return []
    named: dict = {}
    for tool in tools:
        prev = named.get(tool.name)
        guarded = bool((getattr(tool, "metadata", None) or {}).get("guarded"))
        if prev is None or guarded:
            named[tool.name] = tool
    names = [name for name in spec.tool_names if name in named]
    # 专科查询轮去掉写工具，漏判时不能再走进旧抽槽写流程。
    if not allow_write:
        names = [name for name in names if name not in _WRITE_TOOL_NAMES]
    return [named[name] for name in names]
