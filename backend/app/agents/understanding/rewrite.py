"""助手问题重写：把多轮省略补成可独立执行的一句，不改账本原文。"""

# AssistantService 在上下文打包后、跑图前调用；只有送入模型的末条用户消息可被改写，MySQL 原话保持不变。
# 是否改写只依据指代/省略信号与硬边界，不再依赖规则路由结果；宁可不改，也不能添加用户意图。
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from app.agents.memory import is_chitchat
from app.agents.understanding.boundary import is_label, is_medical
from app.agents.writes.policy import is_bare_ingredient
from app.llm.json import invoke_structured

# 指代与改删动词提示当前句可能依赖前文，但仍要结合领域词和历史判断，不能见词就改写。
_FOLLOW = re.compile(r"(这个|那个|他|她|它|刚才|上面|按上次|同上|改成|改为|删了|加上|去掉)")
# 代词指代：对象名不在本句里，规则路由即使命中专科也补不出对象，必须走改写模型。
_ANAPHORA = re.compile(r"(他|她|它|这个|那个|刚才那个|按上次|同上)")
# 句内已带明确领域对象时通常可独立执行，减少不必要的模型重写。
_DOMAIN = re.compile(
    r"(体重|身高|公斤|kg|冰箱|午餐|早餐|晚餐|加餐|档案|方案|指南|食韵|菜谱|过敏|忌口|热量)"
)
# 完全由指代构成的句子即使无历史也属于待补全输入；没有可补上下文时会安全回落原话。
_PRONOUN_ONLY = re.compile(r"^(这个|那个|它|刚才那个|按上次的?)$")
# 已带具体对象名的完整指令（把X删了/把X改成…）不需要改写，避免模型改动专名。
_EXPLICIT_OBJECT = re.compile(
    r"^[把将](?P<obj>[^，。！？,.!?]{1,12}?)(?:删了|删掉|删除|去掉|加上|改成|改为|换掉|加进|放进)"
)


class RewriteOut(BaseModel):
    # changed 用于观测模型是否实际补全；最终采用仍以程序的空值和长度守卫为准。
    rewritten: str = Field(description="可独立执行的完整用户指令，数字和专名必须保持原样")
    changed: bool = Field(default=False, description="是否相对原话做了补全")


def _has_explicit_object(blob: str) -> bool:
    """指令自带具体对象名（非代词）时视为完整指令。"""
    match = _EXPLICIT_OBJECT.match(blob)
    return bool(match and not _ANAPHORA.search(match.group("obj")))


def needs_rewrite(text: str, history: list[dict[str, Any]] | None = None) -> bool:
    blob = (text or "").strip()
    # 闲聊、医疗和配料表都有固定处理通道，重写反而可能破坏边界判定。
    if not blob or is_chitchat(blob) or is_medical(blob) or is_label(blob):
        return False
    # 工具消息等角色不提供用户指代上下文，只拿真实问答双方文本。
    prior = [item for item in (history or []) if item.get("role") in {"user", "assistant"}]
    has_domain = bool(_DOMAIN.search(blob))
    explicit = _has_explicit_object(blob)
    # 代词指代句（且无对象名与领域词）必须改写补全，例如「把他删了」。
    if prior and _ANAPHORA.search(blob) and not has_domain and not explicit:
        return True
    # 已带具体对象名或领域词的完整指令直接保留，减少模型改写改动专名的风险。
    if explicit or has_domain:
        return False
    if not prior:
        # 无历史时只识别明显的纯指代或缺对象改删句，其它短句不凭空补全。
        return bool(_PRONOUN_ONLY.match(blob) or blob.startswith(("改成", "改为", "删了")))
    if _FOLLOW.search(blob):
        return True
    # 有历史时极短回答可能是在补充克重、餐次等字段，交给重写模型结合上下文判断。
    return len(blob) <= 12


def rewrite_user_turn(history: list[dict[str, Any]], user_text: str) -> str:
    original = (user_text or "").strip()
    if not needs_rewrite(original, history):
        return original
    lines = []
    # 只带最近 8 条可节省上下文，并限制很久之前的话题污染当前补全。
    for item in history[-8:]:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            lines.append(f"{role}: {content}")
    try:
        data = invoke_structured(
            RewriteOut,
            "你在补全健康助手的当前用户指令。"
            "结合对话历史，把省略、指代、口语补成一句可独立执行的完整中文指令。"
            "不要回答用户，不要添加用户没说的新要求。"
            "数字、食材名、体重公斤数必须保持原样。"
            "原话已经完整时 rewritten 填原话，changed=false。",
            f"对话历史：\n{chr(10).join(lines) or '无'}\n当前用户原话：{original}",
            feature="assistant_rewrite",
            run_name="rewrite.user_turn",
        )
    except Exception:  # noqa: BLE001
        # 重写是可选预处理，失败时必须让原始用户指令继续走主链。
        return original
    rewritten = str(data.rewritten or "").strip()
    # 模型自己判定无需改写时，不能采用它乱填的 rewritten（曾出现把食材名改成陈述句）。
    if not data.changed:
        return original
    # 空结果或异常长结果都不采用，防止模型输出解释、重复历史或膨胀提示词。
    if not rewritten or len(rewritten) > 200:
        return original
    # 原话是纯食材名时，改写必须保留该名字：小模型曾把「蛋糕」写成「冰箱里没有过期食材」。
    if is_bare_ingredient(original) and original not in rewritten:
        return original
    return rewritten


def rewrite_packed_user(packed: list[dict[str, Any]], history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # 只接受末条为 user 的标准打包结构；否则原样返回，避免误改系统约束或历史消息。
    if not packed or packed[-1].get("role") != "user":
        return packed
    original = str(packed[-1].get("content") or "")
    rewritten = rewrite_user_turn(history, original)
    if rewritten == original:
        return packed
    # 仅在实际变化时复制外层列表和末条字典，调用方持有的原始打包对象不被就地修改。
    out = [dict(item) for item in packed]
    out[-1] = {**out[-1], "content": rewritten}
    return out
