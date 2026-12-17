"""营养知识问答：二级缓存 → 检索 → 阈值拒答 → LLM 作答 → 回填引用来源。"""

from __future__ import annotations

import hashlib
from typing import Any

from app.common.exceptions import AppException
from app.core.config import get_settings
from app.infra.cache import cache_get, cache_set
from app.llm.json import invoke_json
from app.modules.knowledge.schemas import AskIn, KnowledgeAnswerOut
from app.rag import search, valid_refs

_SYSTEM = (
    "你是依据官方膳食指南和食品安全国家标准作答的营养食养助手。"
    "只能依据给出的资料片段回答；资料里没有的就直说「指南里没有明确提到」，不要编造数字。"
    "用简体中文口语化作答，300 字以内，给可执行的建议。"
    "按结构化字段填写 answer 与 used（用到的资料序号）。"
)


class KnowledgeService:
    def ask(self, payload: AskIn) -> dict[str, Any]:
        q_norm = " ".join(payload.question.strip().lower().split())
        cache_key = f"rag:ask:{get_settings().milvus_collection}:{payload.top_k}:{hashlib.sha256(q_norm.encode('utf-8')).hexdigest()[:16]}"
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
                "answer": "抱歉，当前营养与食品安全知识库中未检索到与该问题高相关的依据，为避免误导，建议咨询专业临床营养师或更换更具体的饮食问题。",
                "sources": [],
                "refused": True,
            }

        context = "\n\n".join(
            f"[{ref}] 《{hit.source}》· {hit.section}"
            + (f"· 版本状态 {hit.document_status}" if hit.document_status and hit.document_status != "current" else "")
            + f"\n{hit.text}"
            for ref, hit in enumerate(hits, start=1)
        )
        try:
            data = invoke_json(
                _SYSTEM,
                f"资料片段：\n{context}\n\n用户问题：{payload.question}",
                feature="knowledge",
                schema=KnowledgeAnswerOut,
            )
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
                    "source_url": hits[ref - 1].source_url,
                    "document_status": hits[ref - 1].document_status,
                    "published_at": hits[ref - 1].published_at,
                    "effective_at": hits[ref - 1].effective_at,
                    "snippet": hits[ref - 1].snippet or hits[ref - 1].text,
                    "score": hits[ref - 1].score,
                }
                for ref in valid_refs(data.get("used"), len(hits))
            ],
        }
        cache_set(cache_key, result, ttl_sec=1800)
        return result
