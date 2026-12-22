"""硬边界判定：医疗拒答与配料表引导先于任何模型判定；语义业务交 resolver。"""

from __future__ import annotations

import re

# 医疗/求医边界：覆盖诊断、处方、用药（含“吃什么药”“服药”）等明确求医话术；
# 普通营养知识（如“哪些食物蛋白质含量高”）不在此列，仍进入业务专科。
_MEDICAL = re.compile(
    r"(确诊|诊断|处方|开药|用药|吃药|服药|药物|剂量|停药|吃什么药|什么药|"
    r"癌症|肿瘤|血糖降到|血压药|化疗|手术能不能|治好我)",
)
# 配料表/成分表/食查查：对话通道没有图片，固定引导到首页拍照入口。
_LABEL = re.compile(r"(配料表|食查查|成分表|配料/进口)")


def is_medical(text: str) -> bool:
    """是否命中医疗硬边界。"""
    return bool(_MEDICAL.search(text or ""))


def is_label(text: str) -> bool:
    """是否命中配料表固定入口。"""
    return bool(_LABEL.search(text or ""))


def boundary_intent(text: str) -> str | None:
    """返回硬边界意图；未命中返回 None。"""
    if is_medical(text):
        return "refuse_or_handoff"
    if is_label(text):
        return "label"
    return None
