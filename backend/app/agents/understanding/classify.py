"""结构化意图分类：qwen 小模型优先，主模型兜底；两者共用同一份意图定义与提示词。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.llm.json import invoke_structured

# 助手可进入的专科意图；路由结果必须落在这个集合里（原 intent.py 迁入）。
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

    # reason 不参与图路由，只保留分类依据，便于排查模型为何选择某个专科。
    intent: Intent = Field(description="本轮应进入的专科工作流")
    reason: str = Field(default="", description="判断该意图的理由")


class WriteHintResult(BaseModel):
    """写轮提示：独立小模型调用，避免给主意图分类加字段导致 1.5b 分类漂移。"""

    write_hint: str = Field(default="", description="本轮要求修改数据时填 write，否则留空")


# 分类提示词：给出每个意图的边界与易混对照，供 qwen 1.5b 与主模型共用。
_CLASSIFY_PROMPT = (
    "你是膳识家健康助手的意图分类器，只输出 JSON。只选一个 intent。\n"
    "可选意图：\n"
    "- guide：膳食指南/营养科普/食品安全/某食物能不能吃/每天吃多少盐·水·主食/膳食宝塔等通用建议。\n"
    "- fridge_status：冰箱库存、临期、过期、保质期查询，以及给冰箱加食材、改到期日/数量、删食材。\n"
    "- meals：记餐（记一餐/记录午餐/午餐吃了X）、查饮食记录、复刻某餐、删除某餐（如删除这餐、删除昨天的午餐）。\n"
    "- nutrition：我的热量/营养统计、营养汇总、营养趋势、营养周报、四季周记、营养素达成率。\n"
    "- profile：健康档案（身高体重、过敏原、忌口、口味偏好、目标）的查询与增删改，体重增减。\n"
    "- meal_plan：生成/保存/查看膳食方案、换一餐（如把晚餐换掉）；不负责删除已记录的餐。\n"
    "- kitchen：吃什么推荐、菜谱、做法、盲盒、清库存做什么菜。\n"
    "- shiyun：今日食韵、古籍菜谱；提到“食韵”或“古籍菜谱”都归 shiyun（包括问做法）。\n"
    "- label：配料表、成分表、食查查（需要拍照识别）。\n"
    "- chitchat：寒暄问候、感谢、告别。\n"
    "- refuse_or_handoff：求医、诊断、开药、处方、用药、疾病治疗。\n"
    "易混对照（必须遵守）：\n"
    "1. “每天喝多少水/哪些食物蛋白质高/吃什么盐”等通用知识归 guide；只有明确问“我的/我今天/这周”的营养统计、热量、周报、四季周记才归 nutrition。\n"
    "2. “加一份胡萝卜/加个西红柿/把牛奶删了/到期日改成明天”是改冰箱食材，归 fridge_status；不要因为出现食物名归 meals 或 kitchen。\n"
    "3. 做菜推荐（推荐菜、怎么做、吃什么、盲盒、清库存，以及“冰箱里的食材能做什么”）归 kitchen，"
    "即使句子里有“冰箱”也归 kitchen；普通菜谱做法（如番茄炒蛋怎么做）归 kitchen，"
    "只有出现“食韵/古籍菜谱”才归 shiyun；记录/删除/复刻某餐归 meals。\n"
    "4. 提到忌口、过敏原、口味偏好、体重胖了瘦了、身高、目标，都是改或查档案，归 profile；不要归 nutrition 或 kitchen。\n"
    "5. 出现求医、开药、确诊、处方、用药、手术、化疗等归 refuse_or_handoff。\n"
    "6. 若本轮话术含糊且给出了上轮工作流，可延续上轮工作流。\n"
    "示例：哪些食物蛋白质含量高→guide；帮我加个西红柿→fridge_status；"
    "食韵推荐的菜怎么做→shiyun；今天热量够不够→nutrition；把忌口里的香菜去掉→profile。"
)


def _context_block(previous_workflow: str, draft_action: str) -> str:
    """把上轮工作流与未完成写草稿作为已显式标注的上下文，帮助模型承接含糊句。"""
    lines = [f"上轮工作流：{previous_workflow or '无'}"]
    if draft_action:
        lines.append(f"未完成的写草稿动作：{draft_action}")
    return "\n".join(lines)


def classify(text: str, *, previous_workflow: str = "", draft_action: str = "", fast: bool = True) -> RouteResult:
    """调用模型做结构化意图分类；fast=True 走 qwen1.5b（feature=assistant），否则走主模型。

    temperature=0 保证同一输入判定可复现，避免评估门禁因采样抖动而不稳定。
    """
    return invoke_structured(
        RouteResult,
        _CLASSIFY_PROMPT,
        f"{_context_block(previous_workflow, draft_action)}\n用户本轮消息：{text}",
        feature="assistant" if fast else "assistant_route",
        run_name="intent.classify",
        temperature=0.0,
        seed=0,
        # Ollama 本机小模型单线程贪婪解码，避免多线程浮点归约抖动导致门禁不可复现。
        extra_options={"num_thread": 1, "top_k": 1},
    )


# 写轮提示词：只回答“本轮是否明确要求修改数据”，与意图分类解耦。
# 口径偏保守（宁可漏判，交给 is_write_turn 兜底），少误报查询轮可保住流式体验。
_WRITE_HINT_PROMPT = (
    "判断用户这句话是否明确要求修改膳识家数据（命令式：帮我加/删/改/记/保存/生成/换一餐/复刻）。"
    "若明确要求修改，write_hint 填 write；"
    "若是在问有什么、哪些、多少、怎么样、能不能、多久、看看某记录等查询或咨询，write_hint 留空。只输出 JSON。"
    "示例：帮我加个西红柿 填 write；把午餐删了 填 write；冰箱里有什么快过期的 留空；"
    "今天热量够不够 留空；看看我的健康档案 留空；我冰箱里的牛奶还能放多久 留空。"
)


def classify_write_hint(text: str, *, intent: str = "") -> str:
    """独立小模型调用产出写轮提示 write；仅写流程意图会调用，异常由上层吞掉回退兜底。"""
    result = invoke_structured(
        WriteHintResult,
        _WRITE_HINT_PROMPT,
        f"意图：{intent}\n用户本轮消息：{text}",
        feature="assistant",
        run_name="intent.write_hint",
        temperature=0.0,
        seed=0,
        extra_options={"num_thread": 1, "top_k": 1},
    )
    return "write" if str(result.write_hint or "").strip().lower() == "write" else ""
