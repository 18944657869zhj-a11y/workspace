"""声明式预取：按 SkillSpec.prefetch 调用查询工具并写入事实消息。"""

# 原 query_flow 的一长串 if/elif 与 _load_kitchen 关键词分流收敛为注册表声明：
# 预取只读查询能力，不触发确认卡；模型仍可在 agent_tools 里按需补查。
from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import SystemMessage, ToolMessage
from langchain_core.tools import BaseTool

from app.agents.kernel.runtime import invoke_tool, last_user_text
from app.agents.skills.registry import SKILL_BY_INTENT

# 注入给专科的事实前缀：模型只能依据这些数字作答，禁止改写或补造
# result.ground_answer 也识别“当前真实数据”标记，用同一份消息核对回答中的数字。
_FACT_PREFIX = "当前真实数据，回答只能依据这些数字和事实，禁止改写或补造：\n"


async def load_intent_facts(intent: str, state: dict[str, Any], tools: list[BaseTool]) -> dict[str, Any]:
    """按意图声明预取本轮核心事实，写入 SystemMessage；指南额外附一条 ToolMessage 方便引用。"""
    spec = SKILL_BY_INTENT.get(intent)
    if spec is None or not spec.prefetch:
        return {"messages": []}
    named: dict[str, BaseTool] = {tool.name: tool for tool in tools}
    text = last_user_text(list(state.get("messages") or []))
    facts: dict[str, Any] = {}
    guide_raw = ""
    for step in spec.prefetch:
        if step.tool == "ask_guide":
            # 指南走检索原文：保留原始 ToolMessage 供引用编号与 sources_from_tools 统一扫描。
            guide_raw = await named["ask_guide"].ainvoke({"question": text or "膳食指南"})
            facts[step.key or step.tool] = json.loads(guide_raw) if isinstance(guide_raw, str) else guide_raw
            continue
        facts[step.key or step.tool] = await invoke_tool(named[step.tool], dict(step.args))
    payload = json.dumps(facts, ensure_ascii=False, default=str)
    messages: list[Any] = [SystemMessage(content=_FACT_PREFIX + payload)]
    if intent == "guide" and guide_raw:
        messages.append(
            ToolMessage(
                content=guide_raw if isinstance(guide_raw, str) else payload,
                name="ask_guide",
                tool_call_id="guide",
            )
        )
    return {"messages": messages}
