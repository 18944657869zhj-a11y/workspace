"""多智能体 / LangGraph 编排（对齐保险 app/agents）。

对话：orchestrator 组图，runtime 跑图
菜谱：recipe/
单次识图/配料流水线不在这里，见 app.ai
"""

# 包入口只转交运行时的非流式入口；图执行、流式输出和确认续跑仍由 runtime 负责。
from app.agents.kernel.runtime import run_assistant

__all__ = ["run_assistant"]
