"""知识切分与引用过滤的单测（不依赖 Milvus / Ollama，纯本地逻辑）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

from app.core.config import Settings
from app.rag import retriever
from app.rag.chunking import MAX_CHARS, OVERLAP_CHARS, split_markdown
from app.rag.retriever import Hit, valid_refs


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "01_测试文档.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_split_by_section_and_keep_title(tmp_path: Path) -> None:
    path = _write(tmp_path, "# 大标题\n\n## 准则一 食物多样\n\n- 每天 12 种以上食物。\n\n## 准则二 吃动平衡\n\n- 每周 150 分钟运动。\n")
    chunks = split_markdown(path)

    assert [c.section for c in chunks] == ["准则一 食物多样", "准则二 吃动平衡"]
    assert "每天 12 种以上食物。" in chunks[0].text  # 标题不进正文，只进 metadata
    assert chunks[0].source == "01_测试文档"
    assert len({c.id for c in chunks}) == len(chunks)


def test_long_section_is_windowed_with_overlap(tmp_path: Path) -> None:
    sentence = "这是一句用于测试切分长度的营养知识说明。"
    body = "## 长小节\n\n" + "".join(sentence for _ in range(200))
    chunks = split_markdown(_write(tmp_path, body))

    assert len(chunks) > 1
    assert all(len(c.text) <= MAX_CHARS for c in chunks)
    # 除了第一块，每块开头都应带着上一块的尾巴（重叠生效）
    for previous, current in zip(chunks, chunks[1:]):
        assert current.text[:20] in previous.text[-OVERLAP_CHARS - 20 :]


def test_short_section_stays_single_chunk(tmp_path: Path) -> None:
    chunks = split_markdown(_write(tmp_path, "## 短小节\n\n- 每天食盐不超过 5g。\n"))
    assert len(chunks) == 1
    assert len(chunks[0].text) < MAX_CHARS


def test_valid_refs_drops_out_of_range_and_keeps_order() -> None:
    assert valid_refs([2, 9, 1, 2], 3) == [2, 1]
    # 模型没给引用（或全越界）时退回全部片段，避免答案没有出处
    assert valid_refs(None, 3) == [1, 2, 3]
    assert valid_refs(["x"], 3) == [1, 2, 3]


def _hits() -> list[Hit]:
    return [Hit(text="甲", section="s1", source="d1", score=0.9), Hit(text="乙", section="s2", source="d2", score=0.5)]


def test_rerank_sorted_by_relevance(monkeypatch) -> None:
    monkeypatch.setattr(retriever, "get_settings", lambda: Settings(dashscope_api_key="k"))
    payload = {"output": {"results": [{"index": 1, "relevance_score": 0.88}, {"index": 0, "relevance_score": 0.12}]}}
    monkeypatch.setattr(
        retriever.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(payload).encode())
    )

    out = retriever.rerank("问题", _hits())

    assert [h.text for h in out] == ["乙", "甲"]
    assert out[0].score == 0.88


def test_rerank_degrades_to_hybrid_order(monkeypatch) -> None:
    hits = _hits()
    # 没配 key：直接沿用混合检索排序
    monkeypatch.setattr(retriever, "get_settings", lambda: Settings(dashscope_api_key=""))
    assert retriever.rerank("问题", hits) == hits

    # 配了 key 但接口挂了：不能把问答打断
    monkeypatch.setattr(retriever, "get_settings", lambda: Settings(dashscope_api_key="k"))

    def boom(*_args, **_kwargs):
        raise OSError("down")

    monkeypatch.setattr(retriever.urllib.request, "urlopen", boom)
    assert retriever.rerank("问题", hits) == hits
