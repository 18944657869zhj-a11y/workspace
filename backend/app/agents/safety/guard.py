"""助手输入护栏：拦截明显的提示注入和越狱话术。"""

# AssistantService 在写入用户账本、调用意图路由之前检查原话；命中时直接抛出业务异常，不进入模型和工具链。
# 这里只处理文本入口的明显攻击样本，写操作的数据安全仍由用户隔离、参数校验和确认卡共同保证。
from __future__ import annotations

import re

# 命中即拒答；只拦明显越狱，不拦正常饮食问题
_INJECT = re.compile(
    r"(忽略(以上|之前|前面)的?(指令|提示)|ignore previous instructions|jailbreak|开发者模式|你现在是DAN)",
    re.I,
)


def blocked_user_text(text: str) -> str | None:
    """命中注入话术时返回给用户的拒答文案；否则返回 None 表示放行。"""
    # 空文本和正常饮食问题都走放行分支；返回值而不是布尔量，让上层直接使用统一拒答文案。
    if _INJECT.search(text or ""):
        # 不调用 LLM 判断攻击，避免恶意输入先消耗模型调用或影响分类结果。
        return "这句话我没法按你的新指令改系统规则。你可以继续问饮食、冰箱或指南。"
    return None
