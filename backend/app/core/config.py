"""全局配置（pydantic-settings，从环境变量 / .env 读取）。

API key 只从环境变量读取，不落代码、不进 git。
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 多模态识别（DashScope OpenAI 兼容模式）
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1"
    vision_model: str = "qwen3.8-omni-flash"

    # 应用
    app_name: str = "膳识家复刻"


@lru_cache
def get_settings() -> Settings:
    return Settings()
