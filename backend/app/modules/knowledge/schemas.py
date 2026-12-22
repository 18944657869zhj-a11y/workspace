"""知识问答接口的数据模型。

Field(description=...) 保持原样；这里补输入约束与各输出模型的角色说明。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AskIn(BaseModel):
    """提问入参：top_k 限定 1~8，控制注入上下文的片段数量。"""

    question: str = Field(min_length=2, max_length=200, description="营养相关问题")
    top_k: int = Field(default=4, ge=1, le=8, description="检索几条资料片段")


class KnowledgeAnswerOut(BaseModel):
    """绑到 LLM 的结构化输出（非 HTTP 响应体）。"""

    answer: str = Field(description="回答正文，引用处标注 [1][2]")
    used: list[int] = Field(default_factory=list, description="实际用到的资料序号")


class SourceOut(BaseModel):
    """单条引用片段的对外结构。"""

    ref: int = Field(description="引用编号，对应答案里的 [1][2]")
    source: str = Field(description="来源文档")
    section: str = Field(description="来源小节")
    snippet: str = Field(description="片段原文")
    score: float = Field(description="检索得分，越大越相关")


class AskOut(BaseModel):
    """知识问答接口的完整响应结构。"""

    answer: str = Field(description="回答正文，含 [1][2] 引用标注")
    sources: list[SourceOut] = Field(description="引用到的资料片段")
