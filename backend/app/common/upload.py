"""上传校验与 LLM 接口限流共用依赖。"""

from __future__ import annotations

from fastapi import UploadFile

from app.common.exceptions import AppException
from app.core.config import get_settings
from app.infra.cache import check_rate_limit

_ALLOWED_MIMES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}


def read_validated_image(image: UploadFile) -> tuple[bytes, str]:
    """校验上传图片格式与大小（≤ max_upload_bytes）。"""
    mime = (image.content_type or "image/jpeg").lower()
    if mime not in _ALLOWED_MIMES:
        raise AppException(f"仅支持 JPG/PNG/WebP 图片，当前：{mime}", code=40001, status_code=400)
    data = image.file.read()
    if not data:
        raise AppException("上传图片为空", code=40002, status_code=400)
    limit = get_settings().max_upload_bytes
    if len(data) > limit:
        mb = round(limit / (1024 * 1024), 1)
        raise AppException(f"图片过大，请压缩至 {mb}MB 以内", code=41300, status_code=413)
    return data, ("image/jpeg" if mime == "image/jpg" else mime)


def enforce_llm_rate_limit(user_id: int, scope: str = "llm") -> None:
    """按用户滑动窗口限流，防止大模型接口被刷爆。"""
    limit = get_settings().rate_limit_llm_per_min
    if not check_rate_limit(f"rl:{scope}:u:{user_id}", limit=limit, window_sec=60):
        raise AppException("请求过于频繁，请稍后再试", code=42900, status_code=429)
