"""指南专科 Agent：create_agent + ask_guide。"""

from __future__ import annotations

from app.agents.specialist import init_specialist_agent

SYSTEM_PROMPT = (
    "你是膳识家健康助手，负责膳食指南与食品安全问答。"
    "系统消息里的当前真实数据是唯一依据，不要编造指南条文。"
    "若数据拒绝医疗问题，如实转告用户。"
    "回答使用 Markdown：可用标题、列表、加粗和表格。"
    "对比多项数据或流程时，使用 mermaid 代码块画图，不要输出 ECharts 配置。"
)


def init_guide_agent(*, inherit_checkpointer: bool = False):
    return init_specialist_agent(
        "guide_agent", SYSTEM_PROMPT, [], inherit_checkpointer=inherit_checkpointer
    )
