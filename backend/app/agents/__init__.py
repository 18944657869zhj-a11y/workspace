"""多智能体 / LangGraph 编排（对齐保险 app/agents）。

对话：orchestrator + guide / fridge_status
菜谱：recipe/
单次识图/配料流水线不在这里，见 app.ai
"""

from app.agents.orchestrator import run_assistant

__all__ = ["run_assistant"]
