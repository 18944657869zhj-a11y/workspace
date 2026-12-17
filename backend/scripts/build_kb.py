"""PDF → Markdown → 父子块：父块进 MySQL，子块进 Milvus。

链路对齐 hm-insurance/agent-service 的 RAGPipeline：
MinerU 解析出 Markdown（落 data/processed/kb 缓存）→ 标题结构感知切父块 →
500 字重叠窗口切子块 → 先写父块再写子块，子块失败清掉本次写入，不留半篇。

用法（backend 目录）：
    python scripts/build_kb.py --parse-only      # 只解析，产出 data/processed/kb/*.md
    python scripts/build_kb.py                   # 解析 + 入库（已有 md 直接命中缓存）
    python scripts/build_kb.py --only 2023_成人高血压食养指南
    python scripts/build_kb.py --collection shanshijia_knowledge_v3
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.rag.chunking import split_markdown  # noqa: E402
from app.rag.parent_store import replace_parents  # noqa: E402
from app.rag.pipeline import RAW_PDF_DIR, KnowledgePipeline  # noqa: E402
from app.rag.vector_store import close_vector_store, get_vector_store  # noqa: E402

_BACKEND = Path(__file__).resolve().parents[1]
_MANIFEST = _BACKEND / "data" / "source_manifest.json"
EMBED_BATCH = 64  # 一次 1000 段会把 Ollama 的 runner 顶爆


def load_manifest() -> dict[str, dict[str, Any]]:
    documents = json.loads(_MANIFEST.read_text(encoding="utf-8"))["documents"]
    return {item["id"]: item for item in documents}


def check_markdown(path: Path, meta: dict[str, Any]) -> str:
    """入库门禁：非现行版本、空文件、没有标题结构的 Markdown 一律不进向量库。"""
    status = meta.get("status") or "current"
    if not status.startswith("current"):
        raise ValueError(f"非现行文档不参与默认检索：{path.name}（{status}）")
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"没有可入库的 Markdown：{path.name}")
    markdown = path.read_text(encoding="utf-8")
    if not any(line.startswith("#") for line in markdown.splitlines()):
        raise ValueError(f"Markdown 没有标题，切不出章节：{path.name}")
    return markdown


def ingest(markdown_paths: list[Path], manifest: dict[str, dict[str, Any]], collection: str) -> None:
    store = get_vector_store(collection)
    collection_ready = store.client.has_collection(collection)
    total_parents = total_children = 0
    skipped: list[str] = []

    try:
        for path in markdown_paths:
            source = path.stem
            meta = manifest.get(source, {})
            try:
                markdown = check_markdown(path, meta)
            except ValueError as exc:
                skipped.append(str(exc))
                continue

            extra = {
                "source_url": meta.get("notice_url") or meta.get("attachment_url") or meta.get("official_url") or "",
                "document_status": meta.get("status") or "current",
                "published_at": meta.get("published_at") or "",
                "effective_at": meta.get("effective_at") or "",
            }
            parents, children = split_markdown(source, markdown, source_url=extra["source_url"])
            if not children:
                skipped.append(f"切不出子块：{path.name}")
                continue

            old_ids: list[str] = []
            if collection_ready:
                old_ids = [
                    row["pk"]
                    for row in store.client.query(collection, filter=f'source == "{source}"', output_fields=["pk"])
                ]

            # 先父块后子块：子块写失败时父块已被覆盖，重跑一次即幂等修复
            replace_parents(source, parents)
            new_ids = [child.id for child in children]
            try:
                store.add_texts(
                    texts=[child.text for child in children],
                    metadatas=[
                        {
                            "source": child.source,
                            "section": child.section,
                            "parent_id": child.parent_id,
                            "block_type": child.block_type,
                            **extra,
                        }
                        for child in children
                    ],
                    ids=new_ids,
                    batch_size=EMBED_BATCH,
                )
            except Exception:
                store.client.delete(collection, ids=new_ids)
                raise
            collection_ready = True

            kept = set(new_ids)
            obsolete = [pk for pk in old_ids if pk not in kept]
            for start in range(0, len(obsolete), 100):
                store.client.delete(collection, ids=obsolete[start : start + 100])
            total_parents += len(parents)
            total_children += len(children)
            print(f"{source}: 父块 {len(parents)}，子块 {len(children)}（清理旧子块 {len(obsolete)}）")
    finally:
        close_vector_store()

    if skipped:
        print("\n跳过（未入库）：\n  " + "\n  ".join(skipped))
    print(f"\n入库完成：父块 {total_parents} → MySQL，子块 {total_children} → {collection}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", help="只处理指定文档 id（不含 .pdf）")
    parser.add_argument("--collection", default=get_settings().milvus_collection)
    parser.add_argument("--parse-only", action="store_true", help="只解析出 Markdown，不写库")
    parser.add_argument("--force", action="store_true", help="忽略 Markdown 缓存重新解析")
    args = parser.parse_args()

    pdfs = sorted(RAW_PDF_DIR.glob("*.pdf"))
    if args.only:
        wanted = set(args.only)
        pdfs = [pdf for pdf in pdfs if pdf.stem in wanted]
    if not pdfs:
        raise SystemExit(f"{RAW_PDF_DIR} 下没有匹配的 PDF")

    markdown_paths: list[Path] = []
    pipeline = KnowledgePipeline()
    try:
        for pdf in pdfs:
            markdown = pipeline.parse(pdf, force=args.force)
            print(f"解析完成：{pdf.name} → {markdown.name}（{markdown.stat().st_size // 1024} KB）")
            markdown_paths.append(markdown)
    finally:
        pipeline.close()

    if args.parse_only:
        return
    ingest(markdown_paths, load_manifest(), args.collection)


if __name__ == "__main__":
    main()
