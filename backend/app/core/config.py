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
    # 纯文本任务（菜谱、营养建议、知识问答）用小模型，快且够用
    chat_model: str = "qwen4-35b-a3b"
    # 图片任务（拍照识别、配料表、外卖单）才用多模态
    vision_model: str = "qwen3.8-omni-flash"

    # 应用
    app_name: str = "膳识家复刻"
    app_debug: bool = False
    log_level: str = "INFO"
    # 跨域白名单：部署时改成真实前端域名
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # 数据库（MySQL）；真实密码写在 .env 的 DATABASE_URL 里，不要提交
    database_url: str = "mysql+pymysql://root:@127.0.0.1:3306/shanshijia?charset=utf8mb4"

    # 营养知识 RAG：Milvus 向量库（WSL 内 Docker）+ Ollama 本地嵌入模型
    milvus_url: str = "http://127.0.0.1:19530"
    # Milvus 的 database 层级（不是 collection），集合在哪个库就得连哪个库
    milvus_db: str = "shanshijia"
    milvus_collection: str = "shanshijia_knowledge"
    embedding_model: str = "qwen3-embedding:0.6b"
    embedding_dim: int = 1024
    # 用 127.0.0.1 而非 localhost：Windows 会把 localhost 解析成 IPv6(::1)，Ollama 只监听 IPv4
    ollama_base_url: str = "http://127.0.0.1:11434"
    rag_top_k: int = 4

    # 可观测性：Langfuse（自托管，WSL Docker）。key 留空则完全跳过 trace
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_base_url: str = "http://localhost:3000"

    # 鉴权（JWT）
    jwt_secret: str = "shanshijia-dev-secret-change-in-production"
    jwt_expire_minutes: int = 60 * 24 * 7

    # 缓存与限流（Redis；留空或不可达时自动降级为进程内 TTL 缓存）
    redis_url: str = ""
    rate_limit_llm_per_min: int = 20

    # 上传与 RAG 安全阈值
    max_upload_bytes: int = 5 * 1024 * 1024
    # 实测：相关问句混合分 0.17~0.76，无关问句约 0.006，阈值 0.15 只挡纯噪声
    rag_min_score: float = 0.15
    # RAG 重排：key 为空或调用失败时自动跳过，退回混合检索排序
    rerank_url: str = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
    rerank_model: str = "gte-rerank-v2"


@lru_cache
def get_settings() -> Settings:
    return Settings()
