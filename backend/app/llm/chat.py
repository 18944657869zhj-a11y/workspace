"""LangChain 聊天模型单例：纯文本与多模态各一个入口。

分层原因：菜谱/建议/问答只需要文本能力，用小模型更快更省；
图片识别才用多模态模型。两者都从这里取，方便统一调参。
"""

from __future__ import annotations

from functools import lru_cache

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


@lru_cache
def get_chat_model() -> ChatOpenAI:
    """纯文本任务：菜谱生成、营养建议、知识问答。"""
    return _build(get_settings().chat_model)


@lru_cache
def get_vision_model() -> ChatOpenAI:
    """图片任务：拍照识别、配料表解读、外卖单识别。"""
    return _build(get_settings().vision_model)
