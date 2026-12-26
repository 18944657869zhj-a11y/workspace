"""一次主模型结构化理解：意图、写动作和槽位一起产出。"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.agents.understanding.classify import INTENTS, Intent
from app.agents.writes.contract import WRITE_TOOLS
from app.agents.writes.policy import WriteExtract
from app.domain.fridge import INGREDIENT_CATEGORIES
from app.llm.json import invoke_structured

# 预览方案本身不落库，但仍须进入 write_exec，避免专科再自由调用写工具。
WRITE_ACTIONS = frozenset(WRITE_TOOLS) | {"preview_meal_plan"}
UNDERSTAND_FEATURE = "assistant_understand"


class TurnUnderstand(WriteExtract):
    """本轮理解结果：专科意图 + 写动作 + 原有写槽位。"""

    intent: Intent = Field(description="本轮应进入的专科工作流")
    write_action: str = Field(default="", description="本轮写动作，查询或闲聊留空")
    reason: str = Field(default="", description="判断依据，只用于观测")


_UNDERSTAND_PROMPT = (
    "你是膳识家健康助手的本轮理解器，只输出 JSON。\n"
    "结合当前用户原话、近几轮对话和未完成草稿，判断 intent、write_action 和槽位。\n"
    "当前句优先。历史只用于补全省略的对象，例如上一轮删了西红柿后用户说加回去，name 填西红柿。\n"
    "禁止复读上一句助手的追问，例如不要因为助手说过告诉我名称或到期日，就再追问用户已经给出的信息。\n"
    "禁止填写数据库 id。没说的字段留空。信息不够时把追问写进 ask。\n"
    "可选 intent：guide/fridge_status/meals/nutrition/profile/meal_plan/kitchen/shiyun/label/chitchat/refuse_or_handoff。\n"
    "write_action 只能是空，或 add_fridge_item/update_fridge_item/delete_fridge_item/"
    "log_meal/clone_meal/delete_meal/patch_profile/preview_meal_plan/"
    "save_meal_plan/apply_replace_plan_item/save_weekly_report。\n"
    "只查询、询问有没有、看趋势或周报时 write_action 留空。\n"
    "添加冰箱时 name 只填食材名，quantity 填数量文本如 1个。删除或修改时 name 填库存中的食材名。\n"
    "meal_type 用 breakfast/lunch/dinner/snack。日期用 YYYY-MM-DD。\n"
    f"category 只能是{'/'.join(INGREDIENT_CATEGORIES)}。\n"
    "记餐 foods 每项为 {name, weight_g}。删除冰箱时 state 只能是 expired 或 expiring。\n"
    "易混：加食材、改到期、删食材归 fridge_status；记餐/删餐归 meals；改体重身高目标活动量归 profile。\n"
    "明确的口味、习惯、普通忌口不要填 patch_profile，write_action 留空，交给长期记忆直接记住。\n"
    "过敏原、疾病和健康限制仍归 profile。做菜推荐归 kitchen，即使句子里有冰箱。求医开药归 refuse_or_handoff。"
)


def _history_block(history: list[dict[str, Any]] | None) -> str:
    lines: list[str] = []
    for item in (history or [])[-8:]:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            lines.append(f"{role}: {content}")
    return "\n".join(lines) or "无"


def understand_turn(
    text: str,
    *,
    history: list[dict[str, Any]] | None = None,
    previous_workflow: str = "",
    draft_action: str = "",
) -> TurnUnderstand:
    """调用主模型做一次结构化理解；失败由调用方转成固定失败口径。"""
    draft_line = f"未完成的写草稿动作：{draft_action}\n" if draft_action else ""
    user = (
        f"上轮工作流：{previous_workflow or '无'}\n"
        f"{draft_line}"
        f"对话历史：\n{_history_block(history)}\n"
        f"当前用户原话：{(text or '').strip()}"
    )
    return invoke_structured(
        TurnUnderstand,
        _UNDERSTAND_PROMPT,
        user,
        feature=UNDERSTAND_FEATURE,
        run_name="understand.turn",
        temperature=0.0,
    )


def sanitize_write_action(raw: Any) -> str:
    value = str(raw or "").strip()
    return value if value in WRITE_ACTIONS else ""


def sanitize_intent(raw: Any) -> str:
    value = str(raw or "").strip()
    return value if value in INTENTS else ""
