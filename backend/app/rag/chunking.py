"""知识文档切分：Markdown 结构感知切分 + 滑窗。

两步走的理由：
- 先按标题分节：块的语义边界清楚，引用时能明确告诉用户「出自哪一条准则」；
- 再按字符滑窗：单节过长时按句子边界切到 MAX_CHARS 以内，并保留 OVERLAP_CHARS 重叠，
  答案被块边界截断时，后一块仍带着前文尾巴，检索不容易丢上下文。

切分本体用 LangChain 现成组件（MarkdownHeaderTextSplitter + RecursiveCharacterTextSplitter），
这里只补它不管的两件事：稳定 ID（幂等入库的前提）和章节名兜底。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from langchain_text_splitters import (
    MarkdownHeaderTextSplitter,
    RecursiveCharacterTextSplitter,
)

MAX_CHARS = 800  # 单块硬上限：中文 800 字约 500 token，嵌入与提示词都吃得下
OVERLAP_CHARS = 100  # 相邻块重叠长度

# 只按文档大标题与二级标题分节，三级小标题不单独成块（如「### 核心推荐」）
_HEADERS = [("#", "title"), ("##", "section")]
# 中文优先按句末标点断，最后才退到单字符，保证切完仍读得通
_SEPARATORS = ["\n\n", "\n", "。", "；", "，", " ", ""]
_DEFAULT_SECTION = "前言"


@dataclass(frozen=True)
class Chunk:
    """一个可检索的最小知识单元。"""

    id: str  # 稳定 ID：重复入库、换机器都能对上，是幂等的前提
    text: str
    section: str  # 所属小节，如「准则五 少盐少油，控糖限酒」
    source: str  # 来源文档名，如「01_平衡膳食八准则」


def split_markdown(path: Path | str) -> list[Chunk]:
    """把一个 Markdown 文档切成 Chunk 列表。"""
    path = Path(path)
    source = path.stem
    sections = MarkdownHeaderTextSplitter(
        headers_to_split_on=_HEADERS,
        strip_headers=True,  # 标题只进 metadata，不重复混进正文
    ).split_text(path.read_text(encoding="utf-8"))
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=MAX_CHARS,
        chunk_overlap=OVERLAP_CHARS,
        separators=_SEPARATORS,
    )

    chunks: list[Chunk] = []
    for section_index, section in enumerate(sections):
        section_name = section.metadata.get("section") or _DEFAULT_SECTION
        for chunk_index, document in enumerate(splitter.split_documents([section])):
            text = document.page_content.strip()
            if not text:
                continue
            chunks.append(
                Chunk(
                    id=f"{source}#{section_index}-{chunk_index}",
                    text=text,
                    section=section_name,
                    source=source,
                )
            )
    return chunks
