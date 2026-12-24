"""膳识家复刻后端 · FastAPI 入口

薄入口只做装配：配置、日志、中间件、异常处理、路由注册、健康检查。
业务逻辑在 app/modules/ 下按功能域组织。
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from socket import create_connection
from typing import Any
from urllib.parse import urlparse

from app.agents.understanding.intent_bert import warmup_bert
from app.llm.chat import warmup_fast_chat_model
from app.rag.vector_store import warmup_embeddings
from app.common.exceptions import AppException
from app.common.response import failure
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.infra.cache import redis_ready
from app.infra.checkpointer import checkpointer_lifespan
from app.infra.db import init_db, session_scope
from app.modules.assistant.router import router as assistant_router
from app.modules.auth.router import router as auth_router
from app.modules.fridge.router import router as fridge_router
from app.modules.kitchen.router import router as kitchen_router
from app.modules.knowledge.router import router as knowledge_router
from app.modules.meal_plan.router import router as meal_plan_router
from app.modules.meals.router import router as meals_router
from app.modules.nutrition.router import router as nutrition_router
from app.modules.profile.router import router as profile_router
from app.modules.recognize.router import router as recognize_router
from app.modules.shiyun.router import router as shiyun_router
from app.modules.usage.router import router as usage_router
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
 
# 模块导入阶段完成配置解析与日志初始化，保证后续各模块取 logger 时格式已就绪
settings = get_settings()
configure_logging(settings.log_level)
logger = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时建表（幂等）。数据库不可用则启动失败，避免带病运行。"""
    logger.info("应用启动中：%s", settings.app_name)
    init_db()
    # 预热三项较重资源（BERT 意图模型、嵌入模型、本机小模型），失败只降级不阻断启动
    bert_ok = warmup_bert()
    embed_ok = warmup_embeddings()
    fast_ok = warmup_fast_chat_model()
    logger.info(
        "数据库就绪，BERT=%s embedding=%s 小模型=%s，服务可接收请求",
        "已加载" if bert_ok else "未加载",
        "已加载" if embed_ok else "未加载",
        "已加载" if fast_ok else "未加载",
    )
    # 检查点 saver 挂到 app.state，供助手路由经 _checkpointer(request) 取用
    async with checkpointer_lifespan() as saver:
        app.state.checkpointer = saver
        yield
    logger.info("应用已关闭")


app = FastAPI(title=settings.app_name, debug=settings.app_debug, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由：每个功能域一个 router，见 app/modules/
for _router in (
    auth_router,
    profile_router,
    recognize_router,
    meals_router,
    nutrition_router,
    meal_plan_router,
    fridge_router,
    kitchen_router,
    knowledge_router,
    shiyun_router,
    assistant_router,
    usage_router,
):
    app.include_router(_router)


@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
    """可预期的业务异常：不打堆栈，返回结构化错误。"""
    logger.warning("业务异常 %s %s -> %s", request.method, request.url.path, exc.message)
    return JSONResponse(status_code=exc.status_code, content=failure(exc.code, exc.message))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """兜底：未预期异常记完整堆栈，对外只返回结构化 500，不泄漏内部细节。"""
    logger.exception("未捕获异常 %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content=failure(50000, "服务内部错误"))


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """记录每个请求的方法、路径、状态码与耗时，慢接口排障靠它。"""
    start = time.perf_counter()
    response = await call_next(request)
    cost_ms = (time.perf_counter() - start) * 1000
    logger.info(
        "%s %s -> %s (%.0f ms)",
        request.method, request.url.path, response.status_code, cost_ms,
    )
    return response


@app.get("/health", summary="健康检查")
def health_check() -> dict[str, Any]:
    """供负载均衡 / K8s 探活，探测数据库、缓存与向量库连通性。"""
    checks = {"mysql": _mysql_ok(), "redis": redis_ready(), "milvus": _tcp_ok(settings.milvus_url)}
    return {"status": "ok" if all(checks.values()) else "degraded", "checks": checks}


def _mysql_ok() -> bool:
    try:
        with session_scope() as session:
            session.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001
        return False


def _tcp_ok(url: str) -> bool:
    """只探端口，不建 Milvus 客户端：避免探活失败把脏连接留在进程里。"""
    parsed = urlparse(url)
    try:
        with create_connection((parsed.hostname or "127.0.0.1", parsed.port or 80), timeout=0.5):
            return True
    except OSError:
        return False
