"""意图路由：规则优先，未命中再结构化 LLM（对齐保险 intent_router）。"""

# 上游 orchestrator/runtime 传入本轮原话、强制意图和上轮工作流，下游只消费返回的专科键。
# 本模块组合硬边界、关键词、本地 BERT 与结构化 LLM，不查业务数据，也不直接执行写动作。
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.agents.intent_bert import MIN_CONFIDENCE, _bundle, predict_intent
from app.agents.memory import is_chitchat
from app.llm.json import invoke_structured

# 助手可进入的专科意图；路由结果必须落在这个集合里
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
# Pydantic 的 Literal 负责模型输出校验，INTENTS 负责程序入口和预测结果校验，两道都禁止未知节点名。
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

    # reason 不参与图路由，只保留分类依据，便于排查模型为何选择某个专科。
    intent: Intent = Field(description="本轮应进入的专科工作流")
    reason: str = Field(default="", description="判断该意图的理由")


# 医疗边界：命中即拒答，优先于其他业务意图
# 只覆盖明确求诊断、处方或治疗的话术；普通营养知识仍可进入指南或营养专科。
_MEDICAL = re.compile(
    r"(确诊|诊断|处方|开药|用药|癌症|肿瘤|血糖降到|血压药|化疗|手术能不能|治好我)",
)
# 配料表在对话中只负责引导到拍照入口，不能因出现"成分"就让文本模型假装识图。
_LABEL = re.compile(r"(配料表|食查查|成分表|配料/进口)")
# 冰箱正则同时覆盖库存状态、添加和删除；否定式"没加/没删"用于承接未完成的写草稿。
_FRIDGE = re.compile(
    r"(冰箱|临期|过期|到期日|保质期|库存|还剩什么|快坏了|"
    r"加一份|加一个|加个|加份|加点|加一点|添加|加上|放进去|放入|放进|加进去|加进|"
    r"删掉|删除|删了|丢掉|去掉|移除|不要了|没加|没有加)"
)
# 记餐规则要求明确记录话术，或餐次与"吃了/克重"的组合，降低普通谈吃被误判为落库的概率。
_MEALS = re.compile(
    r"(记一餐|记午餐|记早餐|记晚餐|记下午餐|今天吃了|三餐记录|复刻|删掉这餐|删除这餐|删除一餐|饮食记录|"
    r"帮我记录|记录一下|(早餐|午餐|晚餐|早饭|午饭|晚饭).{0,6}吃了|"
    r"(删除|删掉|删了|去掉).{0,8}(午餐|早餐|晚餐|加餐|这餐|那餐)|"
    r"(午餐|早餐|晚餐|加餐).{0,6}(删除|删掉|删了|去掉|复刻))"
)
# 下列正则分别识别营养统计、档案、方案、厨房、食韵和指南的强领域词。
_NUTRITION = re.compile(r"(营养汇总|吃了多少|热量够不够|营养趋势|营养周报|四季周记|达成率)")
_PROFILE = re.compile(
    r"(健康档案|过敏原|忌口|身高|体重|改档案|我的档案|口味偏好|胖了|瘦了|长胖|变胖|变瘦|重了|轻了|增重|减重|涨了)"
)
# 写流程后的质疑句必须回到原专科，避免「没变啊」被 BERT 判成营养/闲聊而跑偏。
_CONTRADICTION = re.compile(
    r"(没变|没改|没更新|没生效|没成功|没有变|没有改|没删|没加|没有删|没有加|不对|错了|怎么没)"
)
_PLAN = re.compile(r"(膳食方案|一周方案|换一餐|生成方案)")
_KITCHEN = re.compile(r"(吃什么|菜谱|烹饪|怎么做|盲盒|清库存|今晚吃)")
_SHIYUN = re.compile(r"(食韵|古籍菜谱)")
_GUIDE = re.compile(r"(膳食指南|每天吃多少盐|食品安全|能不能吃)")
# 写流程中的短确认句，延续上一轮专科
# 先剥离空白和中英文标点再整句匹配，避免"好的，那今天吃什么"被误当成纯确认。
_ACK = re.compile(r"^(确定|确认|好的|是的|可以|行)$")
# 只有这些专科存在跨轮写确认；闲聊或指南中的"可以"不应延续成业务写入。
_WRITE_FLOWS = frozenset({"fridge_status", "meals", "profile", "meal_plan", "nutrition"})


def rule_route(message: str, previous_workflow: str = "") -> Intent | None:
    """关键词规则路由。命中返回意图；没命中返回 None，交给 BERT 或 LLM。"""
    text = message.strip()
    # 空输入没有可分类语义，使用指南作为稳定默认节点，而不是随机沿用上次写流程。
    if not text:
        return "guide"
    ack = re.sub(r"[\s，。！？、,.!?~～]", "", text)
    # 确认短句本身没有业务词，必须借上轮工作流回到原专科，后续由 checkpoint 处理真实确认。
    if previous_workflow in _WRITE_FLOWS and _ACK.match(ack):
        return previous_workflow  # type: ignore[return-value]
    # 用户质疑上一轮改删是否成功时仍留在原写流程，避免"没变啊"被判成营养或闲聊。
    if previous_workflow in _WRITE_FLOWS and _CONTRADICTION.search(text):
        return previous_workflow  # type: ignore[return-value]
    # 安全和固定入口优先于一切业务关键词，防止"给我开药并记一餐"误入记餐。
    if _MEDICAL.search(text):
        return "refuse_or_handoff"
    if is_chitchat(text):
        return "chitchat"
    if _LABEL.search(text):
        return "label"
    # 更具体的业务词优先于冰箱/指南这类宽词
    # 同一句话含多个领域词时，下面的先后顺序就是确定性的冲突消解规则。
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
    # None 是明确的"规则证据不足"信号，调用方不能把它当成闲聊。
    return None


def llm_route(message: str, previous_workflow: str = "") -> Intent:
    """规则和 BERT 都不够时，用小模型做结构化意图分类；失败回落闲聊。"""
    try:
        # 结构化输出把自然语言分类约束为 RouteResult，避免模型直接返回一段解释给组图使用。
        data = invoke_structured(
            RouteResult,
            "你是膳识家健康助手的意图分类器。"
            "guide=膳食指南/营养知识；fridge_status=冰箱库存查询、添加、修改、删除；meals=记餐与饮食记录；"
            "nutrition=今日营养与周记周报；profile=健康档案；meal_plan=膳食方案；"
            "kitchen=吃什么/烹饪/盲盒；shiyun=食韵；label=配料表但不要识图；"
            "chitchat=寒暄闲聊；refuse_or_handoff=求医嘱、诊断、开药。"
            "若本轮话术含糊且上轮工作流明确，可延续上轮工作流。",
            f"上轮工作流：{previous_workflow or '无'}\n用户本轮消息：{message}",
            feature="assistant",
        )
        intent = str(data.intent or "").strip()
        # 即使模型绕过了类型约束，未知意图也不能进入 StateGraph 节点名。
        if intent in INTENTS:
            return intent  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        # 路由模型不可用时不阻断主回答；闲聊节点无工具，是失败时的最小副作用出口。
        pass
    return "chitchat"


def _hard_route(message: str, previous_workflow: str = "") -> Intent | None:
    """BERT 之前必须先定下来的意图：拒答、闲聊、配料表、空消息、写流程确认句。"""
    # 这里复用规则但只提前接受固定边界意图，让普通业务意图仍有机会使用 BERT 分类。
    intent = rule_route(message, previous_workflow)
    if intent in {"refuse_or_handoff", "chitchat", "label"}:
        return intent
    # 档案体重变化和写流程质疑句由确定性规则锁定专科，不能被 BERT 判成营养。
    if intent == "profile":
        return "profile"
    if previous_workflow in _WRITE_FLOWS and _CONTRADICTION.search(message or ""):
        return previous_workflow  # type: ignore[return-value]
    if not (message or "").strip():
        return "guide"
    ack = re.sub(r"[\s，。！？、,.!?~～]", "", (message or "").strip())
    # 再查一次确认句是因为 rule_route 返回的原专科不在上面的固定边界集合中。
    if previous_workflow in _WRITE_FLOWS and _ACK.match(ack):
        return previous_workflow  # type: ignore[return-value]
    return None


def resolve_intent(
    message: str,
    forced: str | None = None,
    previous_workflow: str | None = None,
) -> Intent:
    """意图总入口：强制意图 > 硬规则 > BERT（够置信）> 规则/LLM。"""
    # 前端强制意图也必须在白名单内，非法值不能绕过安全和目录约束。
    if forced and forced in INTENTS:
        return forced  # type: ignore[return-value]
    previous = previous_workflow or ""
    # 医疗、配料表和确认句不经过 BERT，避免统计分类覆盖确定性业务边界。
    hard = _hard_route(message, previous)
    if hard:
        return hard
    if _bundle() is not None:
        pred = predict_intent(message)
        # 只有标签合法且达到阈值才采信本地模型，低置信度直接交给结构化 LLM。
        if pred and pred.get("intent") in INTENTS and float(pred.get("confidence") or 0) >= MIN_CONFIDENCE:
            intent = pred["intent"]
            # 写流程中的口误容易被判成医疗；本句没有硬医疗词时优先保住未完成业务流程。
            if intent == "refuse_or_handoff" and previous in _WRITE_FLOWS and not _MEDICAL.search(message or ""):
                return previous  # type: ignore[return-value]
            return intent  # type: ignore[return-value]
        # 模型包可用但预测不足时不再重复跑规则，直接进入语义分类兜底。
        # 与下面无 BERT 分支保持一致：写流程中的跟进句不能被模型判成医疗而跳分支。
        decided = llm_route(message, previous)
        if decided == "refuse_or_handoff" and previous in _WRITE_FLOWS and not _MEDICAL.search(message or ""):
            return previous  # type: ignore[return-value]
        return decided

    # 没有本地模型时才使用完整关键词优先级，再以 LLM 处理未命中语句。
    intent = rule_route(message, previous) or llm_route(message, previous)
    # 记餐进行中的口误不能被模型判成求医，除非本句真有医疗词。
    # 真正的医疗词已在 _hard_route 提前返回，因此这里只修正模型误报，不放宽医疗硬边界。
    if intent == "refuse_or_handoff" and previous in _WRITE_FLOWS and not _MEDICAL.search(message or ""):
        return previous  # type: ignore[return-value]
    return intent
