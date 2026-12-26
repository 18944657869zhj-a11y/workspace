"""官方 PDF 入库：MinerU 解析 → Markdown 缓存 → 父子块切分 → 先写 MySQL 再写 Milvus。

写法对齐 hm-insurance/agent-service 的 RAGPipeline。不做大模型改写 Markdown：
食养指南单本几十万字，一次塞不进上下文；数字也不许被模型改写。
Markdown 命中缓存就不再调 MinerU。表格整块不参与 500 字窗口切分。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from app.core.config import get_settings
from app.rag.models import ChildChunk, KbParentChunk
from app.rag.repository import ParentChunkRepository
from app.rag.vector_store import get_vector_store

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
RAW_PDF_DIR = _BACKEND_ROOT / "data" / "raw" / "pdf"
PROCESSED_KB_DIR = _BACKEND_ROOT / "data" / "processed" / "kb"

HEADERS_TO_SPLIT_ON = [("#", "h1"), ("##", "h2"), ("###", "h3"), ("####", "h4")]
SECTION_SEP = " › "
CHILD_SIZE = 500
CHILD_OVERLAP = 50
_MAX_TABLE_CHARS = 4000  # 单表上限：再大就按整行切并重复表头，绝不切在单元格中间
_DEFAULT_SECTION = "未分节"
_TABLE_RE = re.compile(r"(<table>.*?</table>)", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,4})\s+\S")
EMBED_BATCH = 64  # 一次 1000 段会把 Ollama 的 runner 顶爆

_MARKDOWN_SPLITTER = MarkdownHeaderTextSplitter(
    headers_to_split_on=HEADERS_TO_SPLIT_ON,
    strip_headers=True,
)
_CHILD_SPLITTER = RecursiveCharacterTextSplitter(
    chunk_size=CHILD_SIZE,
    chunk_overlap=CHILD_OVERLAP,
    separators=["\n\n", "\n", "。", "；", ";", "，", ",", ""],
)


def _digest(*parts: Any) -> str:
    raw = "\n".join(str(part if part is not None else "") for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def parent_id(source: str, section: str) -> str:
    """父块 ID 只跟文档和章节绑定：章节内容更新时原地覆盖，不产生孤儿子块。"""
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
) -> tuple[list[KbParentChunk], list[ChildChunk]]:
    """Markdown → 父块 + 子块。父块存章节全文，子块带 parent_id 与章节路径前缀。"""
    parents: list[KbParentChunk] = []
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
        occurrences[title] = occurrences.get(title, 0) + 1
        ordinal = occurrences[title]
        pid = parent_id(source, title if ordinal == 1 else f"{title}#{ordinal}")
        parents.append(
            KbParentChunk(id=pid, source=source, section=title, content=content, source_url=source_url)
        )

        header = "\n".join(section_path(document.metadata)) or _DEFAULT_SECTION
        for kind, unit in _units(content):
            text = f"{header}\n{unit}"
            if text in seen_children:
                continue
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


class KnowledgePipeline:
    """入库流水线：解析 PDF，切父子块，父块进 MySQL，子块进 Milvus。"""

    def __init__(
        self,
        vector_store: Any = None,
        output_dir: Path | None = None,
        collection: str | None = None,
    ) -> None:
        self._vector_store = vector_store
        self._output_dir = output_dir or PROCESSED_KB_DIR
        self._collection = collection
        self._mineru: Any = None
        self._parents = ParentChunkRepository()

    @property
    def mineru(self) -> Any:
        """懒加载 MinerU 客户端：后端服务不解析 PDF，启动时不该依赖这个包。"""
        if self._mineru is None:
            try:
                from mineru import MinerU
            except ImportError as exc:  # pragma: no cover - 只在缺依赖时触发
                raise RuntimeError("缺少 mineru-open-sdk，先执行：uv add mineru-open-sdk") from exc
            api_key = get_settings().mineru_api_key
            if not api_key:
                raise RuntimeError("缺少 MINERU_API_KEY，请在 backend/.env 里补上")
            self._mineru = MinerU(api_key)
        return self._mineru

    def markdown_path(self, stem: str) -> Path:
        return self._output_dir / f"{stem}.md"

    def parse(self, pdf_path: Path, *, force: bool = False) -> Path:
        """解析单个 PDF，返回 Markdown 路径；已有非空缓存时直接命中。"""
        target = self.markdown_path(pdf_path.stem)
        if not force and target.is_file() and target.stat().st_size > 0:
            return target

        try:
            result = self.mineru.extract(str(pdf_path), table=True)
        except Exception as exc:  # noqa: BLE001
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (401, 403):
                raise RuntimeError(
                    f"MinerU 鉴权失败（HTTP {status}）：backend/.env 里的 MINERU_API_KEY 无效或已过期，"
                    "去 https://mineru.net/apiManage/token 重新申请"
                ) from exc
            raise
        if result.state != "done" or not result.markdown:
            raise RuntimeError(
                f"MinerU 解析失败：{pdf_path.name}（state={result.state} {result.error or ''}）"
            )
        self._output_dir.mkdir(parents=True, exist_ok=True)
        target.write_text(result.markdown, encoding="utf-8")
        return target

    def ingest(
        self,
        markdown_path: Path,
        extra: dict[str, Any] | None = None,
    ) -> tuple[int, int]:
        """单篇入库：切分 → 先写父块 → 再写子块；子块失败清掉本次写入。"""
        extra = extra or {}
        source = markdown_path.stem
        markdown = markdown_path.read_text(encoding="utf-8")
        parents, children = split_markdown(source, markdown, source_url=extra.get("source_url") or "")
        if not children:
            raise ValueError(f"切不出子块：{markdown_path.name}")

        store = self._vector_store or get_vector_store(self._collection)
        collection = self._collection or get_settings().milvus_collection
        old_ids: list[str] = []
        if store.client.has_collection(collection):
            old_ids = [
                row["pk"]
                for row in store.client.query(
                    collection, filter=f'source == "{source}"', output_fields=["pk"]
                )
            ]

        # 先父块后子块：子块写失败时父块已被覆盖，重跑一次即幂等修复
        self._parents.replace(source, parents)
        new_ids = [child.id for child in children]
        metadata = {
            "source_url": extra.get("source_url") or "",
            "document_status": extra.get("document_status") or "current",
            "published_at": extra.get("published_at") or "",
            "effective_at": extra.get("effective_at") or "",
        }
        try:
            store.add_texts(
                texts=[child.text for child in children],
                metadatas=[
                    {
                        "source": child.source,
                        "section": child.section,
                        "parent_id": child.parent_id,
                        "block_type": child.block_type,
                        **metadata,
                    }
                    for child in children
                ],
                ids=new_ids,
                batch_size=EMBED_BATCH,
            )
        except Exception:
            store.client.delete(collection, ids=new_ids)
            raise

        kept = set(new_ids)
        obsolete = [pk for pk in old_ids if pk not in kept]
        for start in range(0, len(obsolete), 100):
            store.client.delete(collection, ids=obsolete[start : start + 100])
        return len(parents), len(children)

    def close(self) -> None:
        if self._mineru is not None:
            self._mineru.close()
            self._mineru = None
