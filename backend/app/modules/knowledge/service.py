"""营养知识问答：二级缓存 → 检索 → 阈值拒答 → LLM 作答 → 回填引用来源。

ask 给终端用户，须有检索命中才作答且只引用模型实际用到的片段；retrieve 只取片段，
供助手工具 ask_guide 与 kitchen 上下文拼装使用。缓存键含集合名、top_k 与问题指纹，
避免切换知识库或检索条数后读到旧答案。_SYSTEM 为专科提示词，保持原样。
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.common.exceptions import AppException
from app.core.config import get_settings
from app.infra.cache import cache_get, cache_set
from app.llm.json import invoke_structured
from app.llm.trace import observe_span, set_span_output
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
        # 归一化问题（去多余空白、转小写）后取前 16 位哈希，保证语义相同的问题命中同一缓存
        q_norm = " ".join(payload.question.strip().lower().split())
        cache_key = f"rag:ask:{get_settings().milvus_collection}:{payload.top_k}:{hashlib.sha256(q_norm.encode('utf-8')).hexdigest()[:16]}"
        with observe_span("cache_lookup", input={"question": payload.question, "top_k": payload.top_k}) as span:
            cached = cache_get(cache_key)
            set_span_output(span, {"hit": cached is not None})
        if cached is not None:
            return {**cached, "cached": True}

        try:
            hits = search(payload.question, payload.top_k)
        except Exception as exc:  # noqa: BLE001
            raise AppException(
                f"知识库检索失败（Milvus 是否已启动？）：{exc}", code=50300, status_code=503
            ) from exc
        # 无命中直接拒答，避免模型凭空编造指南数字
        if not hits:
            return {
                "answer": "抱歉，当前营养与食品安全知识库中未检索到与该问题高相关的依据，为避免误导，建议咨询专业临床营养师或更换更具体的饮食问题。",
                "sources": [],
                "refused": True,
            }

        sources = self._sources_from_hits(hits)
        # 给每个片段标上 [ref] 与非现行版本提示，让模型只依据资料作答
        context = "\n\n".join(
            f"[{item['ref']}] 《{item['source']}》· {item['section']}"
            + (f"· 版本状态 {item['document_status']}" if item["document_status"] and item["document_status"] != "current" else "")
            + f"\n{item['text']}"
            for item in sources
        )
        try:
            data = invoke_structured(
                KnowledgeAnswerOut,
                _SYSTEM,
                f"资料片段：\n{context}\n\n用户问题：{payload.question}",
                feature="knowledge",
                run_name="knowledge.answer",
            )
        except Exception as exc:  # noqa: BLE001
            raise AppException(f"回答生成失败：{exc}", code=50000, status_code=500) from exc

        answer = str(data.answer or "").strip()
        if not answer:
            raise AppException("模型没有返回有效回答，请重试", code=50000, status_code=500)

        # 只回填模型实际引用的片段，valid_refs 过滤越界/非法序号
        used = set(valid_refs(data.used, len(hits)))
        result = {
            "answer": answer,
            "sources": [item for item in sources if item["ref"] in used],
        }
        # 缓存 30 分钟，避免相同问题反复检索与调用模型
        cache_set(cache_key, result, ttl_sec=1800)
        return result

    def retrieve(self, payload: AskIn) -> dict[str, Any]:
        """只检索指南片段，不生成回答。助手预取和 ask_guide 走这里。"""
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
        return {"sources": self._sources_from_hits(hits), "refused": False}

    @staticmethod
    def _sources_from_hits(hits: list[Any]) -> list[dict[str, Any]]:
        # 从 1 开始编号，与答案中的 [1][2] 引用标注对应
        return [
            {
                "ref": ref,
                "source": hit.source,
                "section": hit.section,
                "source_url": hit.source_url,
                "document_status": hit.document_status,
                "published_at": hit.published_at,
                "effective_at": hit.effective_at,
                "snippet": hit.snippet or hit.text,
                "text": hit.text,
                "score": hit.score,
            }
            for ref, hit in enumerate(hits, start=1)
        ]
