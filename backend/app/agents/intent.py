"""意图路由：规则优先，未命中再结构化 LLM（对齐保险 intent_router）。"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.agents.memory import is_chitchat
from app.llm.json import invoke_json

Intent = Literal[
    "guide",
    "fridge_status",
    "meals",
    "nutrition",
    "profile",
    "meal_plan",
    "kitchen",
    "shiyun",
    "label",
    "chitchat",
    "refuse_or_handoff",
]
INTENTS: frozenset[str] = frozenset(
    (
        "guide",
        "fridge_status",
        "meals",
        "nutrition",
        "profile",
        "meal_plan",
        "kitchen",
        "shiyun",
        "label",
        "chitchat",
        "refuse_or_handoff",
    )
)


class RouteResult(BaseModel):
    """意图识别结果（含理由，便于观测）。"""

    intent: Intent = Field(description="本轮应进入的专科工作流")
    reason: str = Field(default="", description="判断该意图的理由")


_MEDICAL = re.compile(
    r"(确诊|诊断|处方|开药|用药|癌症|肿瘤|血糖降到|血压药|化疗|手术能不能|治好我)",
)
_LABEL = re.compile(r"(配料表|食查查|成分表|配料/进口)")
_FRIDGE = re.compile(
    r"(冰箱|临期|过期|到期日|保质期|库存|还剩什么|快坏了|"
    r"加一份|加一个|加个|加份|加点|加一点|添加|加上|放进去|放入|放进|加进去|加进|"
    r"删掉|删除|删了|丢掉|去掉|移除|不要了|没加|没有加)"
)
_MEALS = re.compile(
    r"(记一餐|记午餐|记早餐|记晚餐|记下午餐|今天吃了|三餐记录|复刻|删掉这餐|删除这餐|删除一餐|饮食记录|"
    r"帮我记录|记录一下|(早餐|午餐|晚餐|早饭|午饭|晚饭).{0,6}吃了|"
    r"(删除|删掉|删了|去掉).{0,8}(午餐|早餐|晚餐|加餐|这餐|那餐)|"
    r"(午餐|早餐|晚餐|加餐).{0,6}(删除|删掉|删了|去掉|复刻))"
)
_NUTRITION = re.compile(r"(营养汇总|吃了多少|热量够不够|营养趋势|营养周报|四季周记|达成率)")
_PROFILE = re.compile(r"(健康档案|过敏原|忌口|身高|体重|改档案|我的档案|口味偏好)")
_PLAN = re.compile(r"(膳食方案|一周方案|换一餐|生成方案)")
_KITCHEN = re.compile(r"(吃什么|菜谱|烹饪|怎么做|盲盒|清库存|今晚吃)")
_SHIYUN = re.compile(r"(食韵|古籍菜谱)")
_GUIDE = re.compile(r"(膳食指南|每天吃多少盐|食品安全|能不能吃)")
_ACK = re.compile(r"^(确定|确认|好的|是的|可以|行)$")
_WRITE_FLOWS = frozenset({"fridge_status", "meals", "profile", "meal_plan", "nutrition"})


def rule_route(message: str, previous_workflow: str = "") -> Intent | None:
    text = message.strip()
    if not text:
        return "guide"
    ack = re.sub(r"[\s，。！？、,.!?~～]", "", text)
    if previous_workflow in _WRITE_FLOWS and _ACK.match(ack):
        return previous_workflow  # type: ignore[return-value]
    if previous_workflow == "fridge_status" and re.search(r"(没删|没加|没改|没有删|没有加)", text):
        return "fridge_status"
    if _MEDICAL.search(text):
        return "refuse_or_handoff"
    if is_chitchat(text):
        return "chitchat"
    if _LABEL.search(text):
        return "label"
    if _SHIYUN.search(text):
        return "shiyun"
    if _PLAN.search(text):
        return "meal_plan"
    if _PROFILE.search(text):
        return "profile"
    if _MEALS.search(text):
        return "meals"
    if _NUTRITION.search(text):
        return "nutrition"
    if _KITCHEN.search(text):
        return "kitchen"
    if _FRIDGE.search(text):
        return "fridge_status"
    if _GUIDE.search(text):
        return "guide"
    return None


def llm_route(message: str, previous_workflow: str = "") -> Intent:
    try:
        data = invoke_json(
            "你是膳识家健康助手的意图分类器。"
            "guide=膳食指南/营养知识；fridge_status=冰箱库存查询、添加、修改、删除；meals=记餐与饮食记录；"
            "nutrition=今日营养与周记周报；profile=健康档案；meal_plan=膳食方案；"
            "kitchen=吃什么/烹饪/盲盒；shiyun=食韵；label=配料表但不要识图；"
            "chitchat=寒暄闲聊；refuse_or_handoff=求医嘱、诊断、开药。"
            "若本轮话术含糊且上轮工作流明确，可延续上轮工作流。",
            f"上轮工作流：{previous_workflow or '无'}\n用户本轮消息：{message}",
            feature="assistant",
            schema=RouteResult,
        )
        intent = str(data.get("intent") or "").strip()
        if intent in INTENTS:
            return intent  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        pass
    return "guide"


def resolve_intent(
    message: str,
    forced: str | None = None,
    previous_workflow: str | None = None,
) -> Intent:
    if forced and forced in INTENTS:
        return forced  # type: ignore[return-value]
    previous = previous_workflow or ""
    intent = rule_route(message, previous) or llm_route(message, previous)
    # 记餐进行中的口误不能被模型判成求医，除非本句真有医疗词。
    if intent == "refuse_or_handoff" and previous in _WRITE_FLOWS and not _MEDICAL.search(message or ""):
        return previous  # type: ignore[return-value]
    return intent
