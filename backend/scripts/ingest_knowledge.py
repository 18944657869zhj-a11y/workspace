"""把 data/raw/kb/*.md 切分后写入 Milvus（幂等：先删该文档旧片段，再插新片段）。

用法（在 backend 目录下）：
    python scripts/ingest_knowledge.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.rag.chunking import split_markdown  # noqa: E402
from app.rag.vector_store import close_vector_store, get_vector_store  # noqa: E402

_KB_DIR = Path(__file__).resolve().parents[1] / "data" / "raw" / "kb"


def main() -> None:
    files = sorted(_KB_DIR.glob("*.md"))
    if not files:
        raise SystemExit(f"没找到知识文档：{_KB_DIR}")

    settings = get_settings()
    store = get_vector_store()
    collection_ready = store.client.has_collection(settings.milvus_collection)

    total = 0
    for path in files:
        # 前言只是出处说明，不是知识；真正有用的信息都在带标题的小节里
        chunks = [c for c in split_markdown(path) if c.section != "前言"]
        if collection_ready:
            store.delete(expr=f'source == "{path.stem}"')  # 幂等前提：先清旧片段
        store.add_texts(
            # 正文前带上小节标题：问「孕妇要补什么」时，块里有「备孕和孕期妇女膳食指南」才匹配得上
            texts=[f"{chunk.section}\n{chunk.text}" for chunk in chunks],
            metadatas=[{"source": chunk.source, "section": chunk.section} for chunk in chunks],
            ids=[chunk.id for chunk in chunks],
        )
        total += len(chunks)
        print(f"{path.name}: {len(chunks)} 段")

    print(f"入库完成：{len(files)} 个文档，共 {total} 段")
    close_vector_store()


if __name__ == "__main__":
    main()
