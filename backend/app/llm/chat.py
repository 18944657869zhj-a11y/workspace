"""LangChain 聊天模型单例：纯文本与多模态各一个入口。

分层原因：菜谱/建议/问答只需要文本能力，用小模型更快更省；
图片识别才用多模态模型。两者都从这里取，方便统一调参。
"""

from __future__ import annotations

from functools import lru_cache

import httpx
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI

from app.core.config import get_settings


def _http_timeout() -> httpx.Timeout:
    settings = get_settings()
    return httpx.Timeout(
        connect=settings.llm_http_connect_timeout_sec,
        read=settings.llm_http_read_timeout_sec,
        write=30.0,
        pool=settings.llm_http_pool_timeout_sec,
    )


def _http_limits() -> httpx.Limits:
    settings = get_settings()
    return httpx.Limits(
        max_connections=settings.llm_http_max_connections,
        max_keepalive_connections=settings.llm_http_max_keepalive_connections,
    )


@lru_cache
def get_http_client() -> httpx.Client:
    return httpx.Client(limits=_http_limits(), timeout=_http_timeout())


@lru_cache
def get_async_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(limits=_http_limits(), timeout=_http_timeout())


async def close_http_clients() -> None:
    """关闭单例客户端并清 cache，避免旧事件循环上的 AsyncClient 泄漏到后续请求/测试。"""
    if get_http_client.cache_info().currsize:
        get_http_client().close()
    get_http_client.cache_clear()
    if get_async_http_client.cache_info().currsize:
        await get_async_http_client().aclose()
    get_async_http_client.cache_clear()
    get_chat_model.cache_clear()
    get_vision_model.cache_clear()


def reset_http_clients() -> None:
    """测试复位：丢掉旧 client/model 单例，下次按当前配置重建。"""
    if get_http_client.cache_info().currsize:
        get_http_client().close()
    get_http_client.cache_clear()
    get_async_http_client.cache_clear()
    get_chat_model.cache_clear()
    get_vision_model.cache_clear()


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
        http_client=get_http_client(),
        http_async_client=get_async_http_client(),
    )


# 三个模型入口都用 lru_cache 保持单例，避免重复构造客户端
@lru_cache
def get_chat_model() -> ChatOpenAI:
    """纯文本主模型：DashScope 外部平台 deepseek-v4.1-flash-1214（已在 _build 关思考）。"""
    return _build(get_settings().chat_model)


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
