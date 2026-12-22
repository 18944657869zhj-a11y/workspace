"""营养建议 / 周报的 LLM 结构化输出。

Field(description=...) 保持原样；这里补模型角色说明。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AdviceOut(BaseModel):
    """今日膳食改进建议的结构化输出。"""

    advice: str = Field(default="", description="建议正文，引用处标注 [1][2]")
    used: list[int] = Field(default_factory=list, description="实际用到的资料序号")


class WeeklyReportOut(BaseModel):
    """营养周报的总结与下周建议结构化输出。"""

    summary: str = Field(default="", description="100 字以内周报总结")
    next_week_tips: list[str] = Field(default_factory=list, description="下周饮食调整建议")
