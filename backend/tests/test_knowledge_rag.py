"""父子块切分与引用过滤的单测（不依赖 Milvus / Ollama / MySQL）。"""

from __future__ import annotations

import io
import json

from app.core.config import Settings
from app.rag import retriever
from app.rag.pipeline import CHILD_SIZE, parent_id, split_markdown
from app.rag.retriever import Hit, valid_refs

NESTED = """# 三、食养原则和建议

总述。

## （一）吃动平衡

每天活动 6000 步。

### 表1.1 活动量参考

<table><tr><th>人群</th><th>步数</th></tr><tr><td>成人</td><td>6000</td></tr></table>
"""


def test_heading_path_becomes_parent_and_children_link_to_it() -> None:
    parents, children = split_markdown("测试文档", NESTED)

    assert [parent.section for parent in parents] == [
        "三、食养原则和建议",
        "三、食养原则和建议 › （一）吃动平衡",
        "三、食养原则和建议 › （一）吃动平衡 › 表1.1 活动量参考",
    ]
    # 主键只留摘要：文档名进字段，不进 ID
    assert parents[1].id == parent_id("测试文档", "三、食养原则和建议 › （一）吃动平衡")
    assert parents[1].id.startswith("p") and "#" not in parents[1].id
    # 子块正文带完整章节路径，问「吃动平衡」时更容易命中
    assert children[0].text.startswith("三、食养原则和建议")
    assert children[0].parent_id == parents[0].id
    assert all(child.id.startswith("c") and len(child.id) <= 21 for child in children)


def test_duplicate_section_titles_keep_both_parents() -> None:
    markdown = "# 附录 1\n\n甲附录内容。\n\n# 附录 1\n\n乙附录内容。"
    parents, _ = split_markdown("测试文档", markdown)

    assert len(parents) == 2  # 同名章节不能因去重而丢内容
    assert {parent.content for parent in parents} == {"甲附录内容。", "乙附录内容。"}
    assert len({parent.id for parent in parents}) == 2


def test_long_section_splits_but_parent_keeps_full_text() -> None:
    sentence = "这是一句用于测试切分长度的营养知识说明。"
    text = sentence * 120
    parents, children = split_markdown("测试文档", f"# 准则一 食物多样\n\n{text}")

    assert len(children) > 1
    assert all(len(child.text) <= CHILD_SIZE + 40 for child in children)
    assert parents[0].content == text  # 父块不切，喂模型时上下文完整


def test_table_stays_one_child() -> None:
    table = "<table><tr><th>食物</th><th>含量</th></tr>" + "".join(
        f"<tr><td>食物{i}</td><td>{i}</td></tr>" for i in range(30)
    ) + "</table>"
    markdown = f"# 附录1 常见食物嘌呤含量\n\n表1.1 含量表\n\n{table}\n\n表后说明文字。"
    _, children = split_markdown("测试文档", markdown)

    table_children = [child for child in children if child.block_type == "table"]
    assert len(table_children) == 1  # 500 字窗口不能把表格从中间截断
    assert table_children[0].format == "html"
    assert "食物29" in table_children[0].text
    assert any("表后说明" in child.text for child in children)


def test_oversized_parent_keeps_window_around_hit(monkeypatch) -> None:
    filler = "无关段落。" * 900
    content = filler + "关键结论：每天食盐不超过5g。" + filler
    parent = {"section": "三、食养原则", "content": content, "source_url": ""}
    monkeypatch.setattr(retriever, "get_parents", lambda _ids: {"p1": parent})
    snippet = "三、食养原则\n每天食盐不超过5g。"
    hits = [Hit(text=snippet, section="三、食养原则", source="测试文档", score=0.9, snippet=snippet, parent_id="p1")]

    text = retriever._with_parent_context(hits)[0].text

    # 超长章节不整段塞提示词，但命中位置必须留在窗口里
    assert len(text) <= retriever.MAX_PARENT_CHARS
    assert "关键结论" in text


def test_valid_refs_drops_out_of_range_and_keeps_order() -> None:
    assert valid_refs([2, 9, 1, 2], 3) == [2, 1]
    # 模型没给引用（或全越界）时退回全部片段，避免答案没有出处
    assert valid_refs(None, 3) == [1, 2, 3]
    assert valid_refs(["x"], 3) == [1, 2, 3]


def _row(text: str, parent: str, score: float) -> dict:
    return {"entity": {"text": text, "section": "s", "source": "d", "parent_id": parent}, "distance": score}


def test_same_parent_counted_once(monkeypatch) -> None:
    rows = [_row("子块A", "p1", 0.72), _row("子块B", "p1", 0.66), _row("子块C", "p2", 0.60)]
    monkeypatch.setattr(retriever, "get_settings", lambda: Settings(dashscope_api_key="", rag_min_score=0.1))
    monkeypatch.setattr(retriever, "get_vector_store", lambda _c=None: type("S", (), {
        "_collection_hybrid_search": lambda *a, **kw: [rows],
    })())
    monkeypatch.setattr(retriever, "get_parents", lambda _ids: {})

    # 同一章命中两个子块，回溯父块后只留一条，不能把 k 个名额占掉
    assert [h.parent_id for h in retriever.search("问题", 3)] == ["p1", "p2"]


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


def test_observe_span_noop_without_langfuse(monkeypatch) -> None:
    from app.llm import trace

    monkeypatch.setattr(trace, "_handler", lambda: None)
    with trace.observe_span("rag_search", as_type="retriever", input="问") as span:
        assert span is None
        trace.set_span_output(span, {"ok": True})


def test_retrieve_returns_sources_without_answer(monkeypatch) -> None:
    from app.modules.knowledge.schemas import AskIn
    from app.modules.knowledge.service import KnowledgeService
    from app.rag.retriever import Hit

    monkeypatch.setattr(
        "app.modules.knowledge.service.search",
        lambda question, top_k: [
            Hit(text="每天食盐不超过5g。", section="准则", source="指南", score=0.8, snippet="每天食盐不超过5g。")
        ],
    )
    out = KnowledgeService().retrieve(AskIn(question="每天吃多少盐", top_k=4))
    assert "answer" not in out
    assert out["refused"] is False
    assert out["sources"][0]["snippet"] == "每天食盐不超过5g。"


def test_traced_embeddings_keep_inner_vector(monkeypatch) -> None:
    from app.llm import trace
    from app.rag.vector_store import _TracedEmbeddings

    monkeypatch.setattr(trace, "_handler", lambda: None)
    inner = type("Inner", (), {"embed_query": lambda self, text: [0.2, 0.4]})()
    assert _TracedEmbeddings(inner).embed_query("油腻") == [0.2, 0.4]
