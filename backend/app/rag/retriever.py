"""知识检索：dense + BM25 混合召回子块，再按 parent_id 回 MySQL 取父块全文。

融合用加权（dense 0.9 / sparse 0.1）而不是 RRF：本知识库只有几百个子块，
RRF 只认「两路名次」、不认语义分差，会让泛化片段压过真正的语义最佳块。
2026-12 在 420 个子块、12 条用例上实测（关重排、关阈值）：

    现状 相似度+0.1加分   hit@1 75%  hit@3 83%  MRR 0.778
    加权 0.9/0.1         hit@1 75%  hit@3 83%  MRR 0.778
    加权 0.5/0.5         hit@1 75%  hit@3 75%  MRR 0.750
    RRF                  hit@1 75%  hit@3 75%  MRR 0.750

所以选加权融合：排序和原来的手写实现逐条一致，分数还落在 0~1（相关问句 0.65~0.80，
无关问句约 0.34），绝对阈值才有意义 —— RRF 的分数只有 0.016 左右，全被阈值挡住。
换语料或换嵌入模型都要重跑这组对比，别直接照搬。

检索单位是子块（500 字），命中后回 MySQL 取父块整章正文，再交给模型作答：
小块命中准、大块上下文全，表格和数字不会被切断。

调用的是 langchain-milvus 的 _collection_hybrid_search 而不是自己拼两次 client.search()：
两路请求和 ranker 由它构造，Milvus 服务端一次完成融合。
（0.4.0 的 similarity_search 封装不能连查两次，原因见 vector_store._patch_as_list。）
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlparse

from app.core.config import get_settings
from app.core.logging import get_logger
from app.llm.trace import observe_span, set_span_output
from app.rag.parent_store import get_parents
from app.rag.vector_store import get_vector_store

logger = get_logger("rag")

# 加权融合权重：dense 语义为主、BM25 词面为辅（实测见模块说明）
_DENSE_WEIGHT = 0.9
_SPARSE_WEIGHT = 0.1
# 最小召回条数，保证 top_k 很小时也有足够候选去重
_MIN_FETCH = 20
# 父块超过此长度时只取命中子块附近的窗口，防止塞爆上下文
MAX_PARENT_CHARS = 2500
_RERANK_PATH = "/api/v1/services/rerank/text-rerank/text-rerank"


@dataclass(frozen=True)
class Hit:
    """一条检索结果：子块负责命中，父块负责上下文。"""

    text: str
    section: str
    source: str
    score: float
    snippet: str = ""
    parent_id: str = ""
    source_url: str = ""
    document_status: str = ""
    published_at: str = ""
    effective_at: str = ""


def _hit_brief(hit: Hit) -> dict[str, Any]:
    """Langfuse 里只留检索摘要，避免把整章父块正文打进 trace。"""
    return {
        "source": hit.source,
        "section": hit.section,
        "score": hit.score,
        "parent_id": hit.parent_id,
        "snippet": (hit.snippet or hit.text)[:180],
    }


def search(
    question: str,
    top_k: int | None = None,
    collection_name: str | None = None,
    use_rerank: bool | None = None,
) -> list[Hit]:
    """返回按相关度排序的片段列表；空列表说明知识库还没入库。"""
    settings = get_settings()
    k = top_k or settings.rag_top_k
    use_rerank = settings.rerank_enabled if use_rerank is None else use_rerank
    recall = max(k * 5, _MIN_FETCH)

    with observe_span(
        "rag_search",
        as_type="retriever",
        input={"question": question, "top_k": k, "recall": recall, "rerank": bool(use_rerank)},
    ) as search_span:
        with observe_span(
            "milvus_hybrid_search",
            as_type="retriever",
            input={"question": question, "recall": recall},
        ) as milvus_span:
            rows = get_vector_store(collection_name)._collection_hybrid_search(
                question,
                k=recall,
                fetch_k=recall,
                ranker_type="weighted",
                ranker_params={"weights": [_DENSE_WEIGHT, _SPARSE_WEIGHT]},
            )
            set_span_output(
                milvus_span,
                {"hits": 0 if not rows or not rows[0] else len(rows[0])},
            )
        if not rows or not rows[0]:
            set_span_output(search_span, [])
            return []

        hits = [
            Hit(
                text=row["entity"]["text"],
                section=row["entity"].get("section", ""),
                source=row["entity"].get("source", ""),
                score=round(float(row["distance"]), 4),
                snippet=row["entity"]["text"],
                parent_id=row["entity"].get("parent_id", ""),
                source_url=row["entity"].get("source_url", ""),
                document_status=row["entity"].get("document_status", ""),
                published_at=row["entity"].get("published_at", ""),
                effective_at=row["entity"].get("effective_at", ""),
            )
            for row in rows[0]
        ]
        filtered = [h for h in hits if h.score >= settings.rag_min_score]

        # 同一章多个子块命中时只留最高分那条，避免回溯后占满 top_k
        unique: list[Hit] = []
        seen: set[str] = set()
        for hit in filtered:
            if hit.parent_id and hit.parent_id in seen:
                continue
            if hit.parent_id:
                seen.add(hit.parent_id)
            unique.append(hit)

        ranked = (rerank(question, unique) if use_rerank else unique)[:k]
        resolved = _with_parent_context(ranked)
        set_span_output(search_span, [_hit_brief(hit) for hit in resolved])
        return resolved


def _excerpt(content: str, snippet: str, limit: int) -> str:
    """超长父块截取命中子块附近窗口，避免从章首硬切丢掉答案。"""
    body = snippet.split("\n", 1)[-1].strip()
    anchor = content.find(body)
    if anchor < 0:
        return snippet[:limit]
    half = max(limit - len(body), 0) // 2
    begin = max(anchor - half, 0)
    return content[begin : min(anchor + len(body) + half, len(content))]


def _with_parent_context(hits: list[Hit]) -> list[Hit]:
    """子块命中后换成父块正文；查不到或失败则保留子块。"""
    if not hits:
        return hits
    parent_ids = [hit.parent_id for hit in hits if hit.parent_id]
    try:
        with observe_span("parent_fetch", input={"parent_ids": parent_ids}) as span:
            parents = get_parents(parent_ids)
            set_span_output(span, {"found": len(parents)})
    except Exception as exc:  # noqa: BLE001
        logger.warning("父块回查失败，改用子块正文：%s", exc)
        return hits

    resolved: list[Hit] = []
    for hit in hits:
        parent = parents.get(hit.parent_id)
        if not parent:
            resolved.append(hit)
            continue
        content = parent["content"]
        text = (
            _excerpt(content, hit.snippet, MAX_PARENT_CHARS)
            if len(content) > MAX_PARENT_CHARS
            else content
        )
        resolved.append(
            replace(
                hit,
                text=text,
                section=parent["section"] or hit.section,
                source_url=hit.source_url or parent["source_url"],
            )
        )
    return resolved


def rerank(question: str, hits: list[Hit]) -> list[Hit]:
    """调用重排模型重新排序；未配 key 或调用失败时原样返回。"""
    settings = get_settings()
    if not settings.dashscope_api_key or len(hits) < 2:
        return hits
    payload = json.dumps(
        {
            "model": settings.rerank_model,
            "input": {"query": question, "documents": [hit.text for hit in hits]},
            "parameters": {"return_documents": False, "top_n": len(hits)},
        },
        ensure_ascii=False,
    ).encode("utf-8")
    base = urlparse(settings.dashscope_base_url)
    request = urllib.request.Request(
        f"{base.scheme}://{base.netloc}{_RERANK_PATH}",
        data=payload,
        headers={
            "Authorization": f"Bearer {settings.dashscope_api_key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with observe_span(
            "rerank",
            input={"question": question, "count": len(hits)},
            metadata={"model": settings.rerank_model},
        ) as span:
            with urllib.request.urlopen(request, timeout=5) as response:
                results = json.load(response)["output"]["results"]
            ranked = [
                replace(
                    hits[item["index"]],
                    score=round(float(item["relevance_score"]), 4),
                )
                for item in sorted(results, key=lambda item: item["relevance_score"], reverse=True)
            ]
            set_span_output(span, [_hit_brief(hit) for hit in ranked])
            return ranked
    except Exception as exc:  # noqa: BLE001
        logger.warning("重排不可用，沿用混合检索排序：%s", exc)
        return hits


def valid_refs(used: Any, total: int) -> list[int]:
    """把模型返回的引用编号过滤成合法下标；没给或全越界时退回全部片段。"""
    refs: list[int] = []
    if isinstance(used, list):
        for item in used:
            if isinstance(item, int) and 1 <= item <= total and item not in refs:
                refs.append(item)
    return refs or list(range(1, total + 1))
