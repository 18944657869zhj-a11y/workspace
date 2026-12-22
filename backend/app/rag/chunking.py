"""结构感知 + 递归切分：Markdown 标题切父块，500 字重叠窗口切子块。

父块存 MySQL（章节全文，喂模型时上下文完整），子块进 Milvus（语义聚焦、命中准），
子块命中后按 parent_id 回 MySQL 取父块。切法对齐 hm-insurance 的 RAGPipeline：
MarkdownHeaderTextSplitter 拿层级，RecursiveCharacterTextSplitter 切窗口，
章节路径拼进子块正文补充上下文。

唯一的加固是表格：<table> 整块不参与递归切分。500 字窗口会把表格从中间截断，
行和数字对不上，这种错模型自己发现不了。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

# 标题层级由浅到深；拼章节路径时也按这个顺序取
HEADERS_TO_SPLIT_ON = [("#", "h1"), ("##", "h2"), ("###", "h3"), ("####", "h4")]
SECTION_SEP = " › "
# 子块窗口：500 字 + 50 字重叠，保持语义聚焦且跨窗口不丢上下文
CHILD_SIZE = 500
CHILD_OVERLAP = 50
_MAX_TABLE_CHARS = 4000  # 单表上限：再大就按整行切并重复表头，绝不切在单元格中间
_DEFAULT_SECTION = "未分节"
_TABLE_RE = re.compile(r"(<table>.*?</table>)", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,4})\s+\S")

_MARKDOWN_SPLITTER = MarkdownHeaderTextSplitter(
    headers_to_split_on=HEADERS_TO_SPLIT_ON,
    strip_headers=True,  # 标题交给子块正文前缀统一拼，不在内容里重复
)
_CHILD_SPLITTER = RecursiveCharacterTextSplitter(
    chunk_size=CHILD_SIZE,
    chunk_overlap=CHILD_OVERLAP,
    separators=["\n\n", "\n", "。", "；", ";", "，", ",", ""],
)


@dataclass(frozen=True)
class ParentChunk:
    """父块：一个章节的完整正文，存 MySQL。"""

    id: str
    source: str
    section: str
    content: str
    source_url: str = ""


@dataclass(frozen=True)
class ChildChunk:
    """子块：进 Milvus 的检索单元，正文带章节路径，便于问句对齐。"""

    id: str
    text: str
    section: str
    source: str
    parent_id: str
    block_type: str = "text"
    format: str = "text"
    extra: dict[str, Any] = field(default_factory=dict)


def _digest(*parts: Any) -> str:
    raw = "\n".join(str(part if part is not None else "") for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def parent_id(source: str, section: str) -> str:
    """父块 ID 只跟文档和章节绑定：章节内容更新时原地覆盖，不产生孤儿子块。

    ID 只留「p + 20 位摘要」：文档名是独立字段，塞进主键只会让主键又长又难读。
    """
    return f"p{_digest(source, section)}"


def section_path(metadata: dict[str, Any]) -> list[str]:
    """从切分器给的 metadata 里按层级取出标题路径。"""
    return [str(metadata[key]) for _, key in HEADERS_TO_SPLIT_ON if metadata.get(key)]


def _segments(markdown: str) -> list[str]:
    """按标题行把 Markdown 切成「祖先标题 + 本节标题 + 正文」的小段。

    切分器遇到同名标题不会新起一块，而是接着往下拼，「附录 1」这类重复标题就并成一条了。
    先自己切段再逐段交给它，同名章节才能各自成块；祖先标题要带上，
    否则单独喂「## 表 1.1」会丢掉「三、食养原则」这层路径。
    """
    blocks: list[str] = []
    stack: dict[int, str] = {}
    buffer: list[str] = []
    for line in markdown.split("\n"):
        match = _HEADING_RE.match(line)
        if not match:
            buffer.append(line)
            continue
        level = len(match.group(1))
        for deeper in [lv for lv in stack if lv >= level]:
            del stack[deeper]
        stack[level] = line.strip()
        if buffer:
            blocks.append("\n".join(buffer))
        buffer = [stack[lv] for lv in sorted(stack)]
    blocks.append("\n".join(buffer))
    return [block for block in blocks if block.strip()]


def _split_table(table_html: str) -> list[str]:
    """超大表（GB 2760 那种几百行的）只按整行切，并且每片重复首行表头。"""
    if len(table_html) <= _MAX_TABLE_CHARS:
        return [table_html]
    rows = re.findall(r"<tr[^>]*>.*?</tr>", table_html, re.DOTALL | re.IGNORECASE)
    if len(rows) < 3:
        return [table_html]
    header, body = rows[0], rows[1:]
    pieces: list[str] = []
    buffer: list[str] = []
    size = len(header)
    for row in body:
        if buffer and size + len(row) > _MAX_TABLE_CHARS:
            pieces.append("<table>" + header + "".join(buffer) + "</table>")
            buffer, size = [], len(header)
        buffer.append(row)
        size += len(row)
    if buffer:
        pieces.append("<table>" + header + "".join(buffer) + "</table>")
    return pieces


def _units(text: str) -> list[tuple[str, str]]:
    """表格整块作为一个子块（超长表按行切）；其余文字按 500 字重叠窗口切。"""
    units: list[tuple[str, str]] = []
    for part in _TABLE_RE.split(text):
        part = part.strip()
        if not part:
            continue
        if part.startswith("<table>"):
            units.extend(("table", piece) for piece in _split_table(part))
        else:
            units.extend(("text", piece) for piece in _CHILD_SPLITTER.split_text(part))
    return units


def split_markdown(
    source: str,
    markdown: str,
    *,
    source_url: str = "",
) -> tuple[list[ParentChunk], list[ChildChunk]]:
    """Markdown → 父块 + 子块。父块存章节全文，子块带 parent_id 与章节路径前缀。"""
    parents: list[ParentChunk] = []
    children: list[ChildChunk] = []
    occurrences: dict[str, int] = {}
    seen_children: set[str] = set()

    documents = [
        document
        for block in _segments(markdown)
        for document in _MARKDOWN_SPLITTER.split_text(block)
    ]
    for document in documents:
        content = document.page_content.strip()
        if not content:
            continue
        title = SECTION_SEP.join(section_path(document.metadata)) or _DEFAULT_SECTION
        # 同名章节（「附录」「表 3.2」这类重复标题）必须各自成父块，不能当成重复丢掉
        occurrences[title] = occurrences.get(title, 0) + 1
        ordinal = occurrences[title]
        pid = parent_id(source, title if ordinal == 1 else f"{title}#{ordinal}")
        parents.append(
            ParentChunk(id=pid, source=source, section=title, content=content, source_url=source_url)
        )

        header = "\n".join(section_path(document.metadata)) or _DEFAULT_SECTION
        for kind, unit in _units(content):
            text = f"{header}\n{unit}"
            if text in seen_children:
                continue  # 同文同章重复片段对检索没有增益，直接跳过不生成近似 ID
            seen_children.add(text)
            children.append(
                ChildChunk(
                    id=f"c{_digest(source, title, text)}",
                    text=text,
                    section=title,
                    source=source,
                    parent_id=pid,
                    block_type=kind,
                    format="html" if kind == "table" else "text",
                )
            )
    return parents, children
