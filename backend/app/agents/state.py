"""助手父子图共享状态：与 create_agent 的 AgentState 对齐（官方 shared-keys 子图）。"""

# 上游 AssistantService 提供用户、会话和消息，route 节点补工作流字段，专科子图与写流程读取同一份状态。
# 状态会进入 LangGraph checkpoint，因此这些键也是确认卡跨轮续跑时恢复现场的业务上下文。
from __future__ import annotations

from typing import Any, NotRequired

from langchain.agents import AgentState


class AssistantState(AgentState):
    """父图与专科 create_agent 子图共用 messages（add_messages）。"""

    # NotRequired 表示这些键由运行过程逐步补齐，构造初始状态时不必伪造空值。
    # messages 及消息合并规则由 AgentState 继承，这里只扩展膳识家的路由与写入控制字段。
    intent: NotRequired[str]  # 本轮判定出的专科意图
    active_workflow: NotRequired[str]  # 当前正在跑的工作流，通常等于 intent
    previous_workflow: NotRequired[str]  # 上一轮工作流，含糊跟进句可延续
    user_id: NotRequired[int]  # 当前登录用户，工具按此隔离数据
    session_id: NotRequired[str]  # 助手会话 id，checkpoint / 写草稿都按它隔离
    forced_intent: NotRequired[str | None]  # 前端强制意图（API 兼容字段，deprecated）
    # 本轮唯一意图决策（IntentDecision.to_dict()）：由 prepare_run/understand 产出，下游只读不重算。
    intent_decision: NotRequired[dict[str, Any]]
    # 写节点完成追问、取消或落库后都会置位，阻止同一条用户消息再进入专科重复处理。
    write_handled: NotRequired[bool]  # 写流程已处理完本轮，避免专科再生成一遍
