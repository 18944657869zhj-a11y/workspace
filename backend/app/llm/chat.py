"""LangChain 聊天模型单例：纯文本与多模态各一个入口。

分层原因：菜谱/建议/问答只需要文本能力，用小模型更快更省；
图片识别才用多模态模型。两者都从这里取，方便统一调参。
"""

from __future__ import annotations

from functools import lru_cache

from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI

from app.core.config import get_settings


def _build(model: str) -> ChatOpenAI:
    """参数集中在这里：超时、重试、关思考。

    enable_thinking=False：qwen3 系列默认先输出一段思考再给答案，
    实测同一个菜谱任务开思考 5.7s、关思考 2.6s，且输出更完整；
    本项目都是「写菜谱/给建议/抽字段」这类直出任务，不需要思考链。
    """
    settings = get_settings()
    return ChatOpenAI(
        model=model,
        api_key=settings.dashscope_api_key,
        base_url=settings.dashscope_base_url,
        temperature=0.7,
        timeout=90,
        max_retries=1,
        extra_body={"enable_thinking": False},
    )


# 三个模型入口都用 lru_cache 保持单例，避免重复构造客户端
@lru_cache
def get_chat_model() -> ChatOllama:
    """纯文本主模型：本机 Ollama qwen3:8b-q4_K_M（关闭思考链，直出答案）。"""
    settings = get_settings()
    return ChatOllama(
        model=settings.chat_model,
        base_url=settings.ollama_base_url,
        temperature=0.7,
        # qwen3 默认先输出思考过程，关闭后与云端“关思考”口径一致，延迟更低
        reasoning=False,
    )


@lru_cache
def get_vision_model() -> ChatOpenAI:
    """图片任务：拍照识别、配料表解读、外卖单识别。"""
    return _build(get_settings().vision_model)


@lru_cache
def get_fast_chat_model() -> ChatOllama:
    """短任务：问题重写、路由回落、记忆和摘要。"""
    settings = get_settings()
    return ChatOllama(
        model=settings.fast_chat_model,
        base_url=settings.ollama_base_url,
        temperature=0.2,
    )


def warmup_fast_chat_model() -> bool:
    """启动时拉起本地小模型，避免第一次重写再冷加载。"""
    try:
        get_fast_chat_model().invoke("只回复ok")
        return True
    except Exception as exc:  # noqa: BLE001
        from app.core.logging import get_logger

        get_logger("llm").warning("小模型预热失败：%s", exc)
        return False
