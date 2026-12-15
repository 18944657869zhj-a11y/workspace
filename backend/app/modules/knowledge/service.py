"""营养知识问答：二级缓存 → 检索 → 阈值拒答 → LLM 作答 → 回填引用来源。"""

from __future__ import annotations

import hashlib
from typing import Any

from app.common.exceptions import AppException
from app.infra.cache import cache_get, cache_set
from app.llm.json import invoke_json
from app.modules.knowledge.schemas import AskIn
from app.rag import search, valid_refs

_SYSTEM = (
    "你是遵循《中国居民膳食指南（2022）》的营养师。"
    "只能依据给出的资料片段回答；资料里没有的就直说「指南里没有明确提到」，不要编造数字。"
    "用简体中文口语化作答，300 字以内，给可执行的建议。"
    '只输出 JSON：{"answer": "回答正文，引用处标注 [1][2]", "used": [1, 2]}'
)


class KnowledgeService:
    def ask(self, payload: AskIn) -> dict[str, Any]:
        q_norm = " ".join(payload.question.strip().lower().split())
        cache_key = f"rag:ask:{payload.top_k}:{hashlib.sha256(q_norm.encode('utf-8')).hexdigest()[:16]}"
        cached = cache_get(cache_key)
        if cached is not None:
            return {**cached, "cached": True}

        try:
            hits = search(payload.question, payload.top_k)
        except Exception as exc:  # noqa: BLE001
            raise AppException(
                f"知识库检索失败（Milvus 是否已启动？）：{exc}", code=50300, status_code=503
            ) from exc
        if not hits:
            return {
                "answer": "抱歉，当前《中国居民膳食指南（2022）》知识库中未检索到与该问题高相关的依据，为避免误导，建议咨询专业临床营养师或更换更具体的饮食问题。",
                "sources": [],
                "refused": True,
            }

        context = "\n\n".join(
            f"[{ref}] 《{hit.source}》· {hit.section}\n{hit.text}"
            for ref, hit in enumerate(hits, start=1)
        )
        try:
            data = invoke_json(_SYSTEM, f"资料片段：\n{context}\n\n用户问题：{payload.question}")
        except Exception as exc:  # noqa: BLE001
            raise AppException(f"回答生成失败：{exc}", code=50000, status_code=500) from exc

        answer = str(data.get("answer", "")).strip()
        if not answer:
            raise AppException("模型没有返回有效回答，请重试", code=50000, status_code=500)

        result = {
            "answer": answer,
            "sources": [
                {
                    "ref": ref,
                    "source": hits[ref - 1].source,
                    "section": hits[ref - 1].section,
                    "snippet": hits[ref - 1].text,
                    "score": hits[ref - 1].score,
                }
                for ref in valid_refs(data.get("used"), len(hits))
            ],
        }
        cache_set(cache_key, result, ttl_sec=1800)
        return result
