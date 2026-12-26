"""全局配置（pydantic-settings，从环境变量 / .env 读取）。

API key 只从环境变量读取，不落代码、不进 git。
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # DashScope OpenAI 兼容模式
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1"
    # 纯文本任务主模型：DashScope 外部平台 deepseek-v4.1-flash-1214（关思考直出）
    chat_model: str = "deepseek-v4.1-flash-1214"
    # 图片任务（拍照识别、配料表、外卖单）才用多模态
    vision_model: str = "qwen3.8-omni-flash-realtime"
    # 重写、路由回落、记忆、摘要走本机 Ollama 小模型
    fast_chat_model: str = "qwen2.5:1.5b"

    # 应用
    app_name: str = "膳识家复刻"
    app_debug: bool = False
    log_level: str = "INFO"
    # 跨域白名单：部署时改成真实前端域名
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost",
        "http://127.0.0.1",
    ]

    # 数据库（MySQL）；真实密码写在 .env 的 DATABASE_URL 里，不要提交
    database_url: str = "mysql+pymysql://root:@127.0.0.1:3306/shanshijia?charset=utf8mb4"

    # 营养知识 RAG：Milvus 向量库（WSL 内 Docker）+ Ollama 本地嵌入模型
    milvus_url: str = "http://127.0.0.1:19530"    # Milvus 的 database 层级（不是 collection），集合在哪个库就得连哪个库
    milvus_db: str = "shanshijia"
    # 当前语料 4 篇指南（高血压/高脂血症/糖尿病/肥胖）；GB 2760 超 MinerU 200 页上限、
    # 其余三份国标以表格为主切不干净，均未入库。换集合只改这一处或写 MILVUS_COLLECTION
    milvus_collection: str = "shanshijia_knowledge_v3"
    embedding_model: str = "qwen3-embedding:0.6b"
    embedding_dim: int = 1024
    # 用 127.0.0.1 而非 localhost：Windows 会把 localhost 解析成 IPv6(::1)，Ollama 只监听 IPv4
    ollama_base_url: str = "http://127.0.0.1:11434"
    rag_top_k: int = 4
    # 官方 PDF → Markdown 走 MinerU 云端解析，key 留空时解析脚本直接报错
    mineru_api_key: str = "sk-u0Al5Ek2jdrvq4CZzNmSa2eo0HZ48lwqsyQetED7qSSgL9gU"

    # 可观测性：Langfuse（自托管，WSL Docker）。key 留空则完全跳过 trace
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_base_url: str = "http://localhost:3000"
    # 助手调试开关：开启后推送 step 事件（默认关，观测默认 no-op）
    debug_assistant: bool = False
    # 长期记忆（Hermes 式有界整理）：双通道字符上限与单条上限
    memory_enabled: bool = True
    memory_user_char_limit: int = 1375
    memory_agent_char_limit: int = 2200
    memory_entry_max_chars: int = 500
    # 背景长期记忆反思：主模型默认、信号词+每 N 个用户轮兜底
    memory_reflect_enabled: bool = True
    memory_reflect_interval: int = 4
    memory_reflect_model: str = "main"  # main=DeepSeek 主模型；fast=本地 qwen1.5b
    memory_reflect_max_answer_chars: int = 400
    # 回答数字核验开关：默认开启，行为与原实现一致；排查/对比时可关闭
    assistant_ground_answer: bool = True
    # 单节点内 agent_model ⇄ agent_tools 的最大轮次上限
    agent_max_rounds: int = 6

    # 鉴权（JWT）
    jwt_secret: str = "shanshijia-dev-secret-change-in-production"
    jwt_expire_minutes: int = 60 * 24 * 7

    # 缓存与限流（Redis；留空或不可达时自动降级为进程内 TTL 缓存）
    redis_url: str = ""
    rate_limit_llm_per_min: int = 20

    # 全站 Agent 并发闸门（Semaphore）；与 Redis 每用户频率限流独立
    agent_max_concurrency: int = 20
    agent_acquire_timeout_sec: float = 3.0

    # 大模型 HTTP 连接池（httpx 单例注入 ChatOpenAI；读取超时覆盖 90s 级流式/多模态任务）
    llm_http_max_connections: int = 100
    llm_http_max_keepalive_connections: int = 20
    llm_http_connect_timeout_sec: float = 5.0
    llm_http_read_timeout_sec: float = 90.0
    llm_http_pool_timeout_sec: float = 10.0

    # SQLAlchemy 同步连接池参数（不迁移 AsyncEngine）
    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800

    # RabbitMQ 任务队列（aio-pika；rabbitmq_url 为空或不可达时自动降级本地执行）
    rabbitmq_url: str = ""
    mq_enabled: bool = True
    mq_exchange_name: str = "ssj.tasks"
    mq_retry_max: int = 3
    mq_retry_delay_ms: int = 5000
    mq_worker_prefetch: int = 4
    mq_worker_concurrency: int = 4

    # Outbox 本地消息表与 relay 巡检/重试/清理参数
    outbox_poll_interval_sec: float = 1.0
    outbox_batch_size: int = 20
    outbox_max_attempts: int = 10
    outbox_retry_base_sec: float = 5.0
    outbox_retention_days: int = 7
    outbox_lease_sec: int = 120
    outbox_ack_timeout_sec: int = 600
    outbox_failed_retention_days: int = 30

    # 上传与 RAG 安全阈值
    max_upload_bytes: int = 5 * 1024 * 1024
    # 融合分（Milvus WeightedRanker）实测：相关问句 0.65~0.80，无关问句约 0.34，取中间值
    rag_min_score: float = 0.45
    # RAG 重排：跟 chat 共用 DashScope host 与 key，key 为空或调用失败时自动跳过
    # 默认关闭（省一次外部调用）。要用重排就在 .env 里设 RERANK_ENABLED=true
    rerank_enabled: bool = False
    rerank_model: str = "gte-rerank-v2"


@lru_cache
def get_settings() -> Settings:
    # 进程内只解析一次 .env 与环境变量，后续直接复用同一份 Settings
    return Settings()
