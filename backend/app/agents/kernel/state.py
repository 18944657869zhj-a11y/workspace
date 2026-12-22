"""助手图共享状态：与 create_agent 的 AgentState 对齐（官方 shared-keys 子图）。"""

# 上游 AssistantService 提供用户、会话和消息，understand 节点补工作流与决策字段。
# 状态会进入 LangGraph checkpoint，因此这些键也是确认卡跨轮续跑时恢复现场的业务上下文。
from __future__ import annotations

from typing import Any, NotRequired

from langchain.agents import AgentState


class AssistantState(AgentState):
    """单 agent 图与工具节点共用 messages（add_messages）。"""

    # NotRequired 表示这些键由运行过程逐步补齐，构造初始状态时不必伪造空值。
    # messages 及消息合并规则由 AgentState 继承，这里只扩展膳识家的路由与写入控制字段。
    intent: NotRequired[str]  # 本轮判定出的专科意图
    active_workflow: NotRequired[str]  # 当前正在跑的工作流，通常等于 intent
    previous_workflow: NotRequired[str]  # 上一轮工作流，含糊跟进句可延续
    user_id: NotRequired[int]  # 当前登录用户，工具按此隔离数据
    session_id: NotRequired[str]  # 助手会话 id，checkpoint / 写草稿都按它隔离
    # 前端强制意图（API 兼容字段，deprecated）：只作为 resolver 的 forced 输入，不再由预处理回填。
    forced_intent: NotRequired[str | None]
    # 本轮唯一意图决策（IntentDecision.to_dict()）：由 understand 节点产出，下游只读不重算。
    intent_decision: NotRequired[dict[str, Any]]
    # agent_model ⇄ agent_tools 的多轮计数与工具调用序列（供账本与轮次上限使用）。
    agent_rounds: NotRequired[int]
    agent_tool_calls: NotRequired[list[dict[str, Any]]]
    # 本轮技能工具白名单（账本 skills 段）与预取记录（账本 prefetch 段）。
    skill_tools: NotRequired[list[str]]
    prefetch: NotRequired[dict[str, Any]]
    # 写流程已处理完本轮时置位（旧图兼容字段；新图由守卫与确认卡语义承接）。
    write_handled: NotRequired[bool]
