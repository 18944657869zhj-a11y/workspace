"""知识检索：语义（嵌入）为主 + 关键词（BM25）加分的混合检索，返回带出处的片段。

为什么不是标准 RRF：本知识库只有几十段，RRF「两路都出现就加分」会让泛化片段
压过真正的语义最佳块（实测「孕妇需要补什么营养素」时，备孕那一节在两路融合后掉到第 4）。
所以这里用「embedding 相似度为主 + BM25 命中小幅加分」的加权方式，
既保住语义排序，又让「5g」「1700ml」「DRIs」这类词面特征能把对应片段往上顶一点。

这里直接用 pymilvus，而不是 LangChain 的 similarity_search 封装：
langchain-milvus 0.4.0 每次检索都会把 vector_field 列表再追加一次，查第二次就报错。
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from app.core.config import get_settings
from app.core.logging import get_logger
from app.rag.vector_store import get_embeddings, get_vector_store

logger = get_logger("rag")

# 字段名在入库时由 LangChain 建表生成，这里按同一约定读取
_TEXT_FIELD = "text"
_PK_FIELD = "pk"
_DENSE_FIELD = "dense"
_SPARSE_FIELD = "sparse"
# 嵌入向量已归一化（模长约 1），L2 距离与余弦相似度的排序完全一致
_DENSE_PARAMS = {"metric_type": "L2", "params": {}}
_SPARSE_PARAMS = {"metric_type": "BM25", "params": {}}
_SPARSE_BONUS = 0.1  # 词面命中的加分幅度：够把同义块顶上一档，又不至于改写语义排序
# 重排和 chat 走同一个 DashScope 网关，只换路径，少一个配置项
_RERANK_PATH = "/api/v1/services/rerank/text-rerank/text-rerank"


@dataclass(frozen=True)
class Hit:
    """一条检索结果。"""

    text: str  # 片段原文，用于拼提示词与展示
    section: str  # 所属小节，如「准则五 少盐少油，控糖限酒」
    source: str  # 来源文档，如「01_平衡膳食八准则」
    score: float  # 融合分：embedding 相似度(0~1) + BM25 命中加分


def search(question: str, top_k: int | None = None) -> list[Hit]:
    """返回按相关度排序的片段列表；空列表说明知识库还没入库。"""
    settings = get_settings()
    k = top_k or settings.rag_top_k
    recall = max(k * 3, 10)  # 先多召回一些，加完分再截前 k
    client = get_vector_store().client
    fields = [_PK_FIELD, _TEXT_FIELD, "source", "section"]

    dense_rows = client.search(
        settings.milvus_collection,
        data=[get_embeddings().embed_query(question)],
        anns_field=_DENSE_FIELD,
        limit=recall,
        output_fields=fields,
        search_params=_DENSE_PARAMS,
    )
    if not dense_rows or not dense_rows[0]:
        return []

    sparse_rows = client.search(
        settings.milvus_collection,
        data=[question],  # sparse 走 Milvus 内置 BM25，直接传原文
        anns_field=_SPARSE_FIELD,
        limit=recall,
        output_fields=[_PK_FIELD],
        search_params=_SPARSE_PARAMS,
    )
    keyword_hits = {row["entity"][_PK_FIELD] for row in (sparse_rows[0] if sparse_rows else [])}

    hits: list[Hit] = []
    for row in dense_rows[0]:
        entity = row["entity"]
        # 单位向量上的 L2 距离落在 [0, 2]，换算成 0~1 的相似度
        similarity = max(0.0, 1 - float(row["distance"]) / 2)
        bonus = _SPARSE_BONUS if entity[_PK_FIELD] in keyword_hits else 0.0
        hits.append(
            Hit(
                text=entity[_TEXT_FIELD],
                section=entity.get("section", ""),
                source=entity.get("source", ""),
                score=round(similarity + bonus, 4),
            )
        )
    hits.sort(key=lambda hit: hit.score, reverse=True)
    filtered = [h for h in hits if h.score >= settings.rag_min_score]
    # 先按混合分过滤再重排：重排分是 0~1 的相关性，和混合分不同量纲，混用会让阈值失去意义
    return rerank(question, filtered)[:k]


def rerank(question: str, hits: list[Hit]) -> list[Hit]:
    """调用重排模型重新排序；未配 key 或调用失败时原样返回，保证问答不中断。"""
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
        with urllib.request.urlopen(request, timeout=5) as response:
            results = json.load(response)["output"]["results"]
        return [
            Hit(
                text=hits[item["index"]].text,
                section=hits[item["index"]].section,
                source=hits[item["index"]].source,
                score=round(float(item["relevance_score"]), 4),
            )
            for item in sorted(results, key=lambda item: item["relevance_score"], reverse=True)
        ]
    except Exception as exc:  # noqa: BLE001
        logger.warning("重排不可用，沿用混合检索排序：%s", exc)
        return hits


def valid_refs(used: Any, total: int) -> list[int]:
    """把模型返回的引用编号过滤成合法下标；模型没给或全越界时退回全部片段。"""
    refs: list[int] = []
    if isinstance(used, list):
        for item in used:
            if isinstance(item, int) and 1 <= item <= total and item not in refs:
                refs.append(item)
    return refs or list(range(1, total + 1))
