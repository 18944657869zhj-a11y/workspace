"""密码哈希（PBKDF2-HMAC-SHA256）与 HS256 JWT 鉴权依赖。

不依赖外部加密/JWT C 扩展，标准库即可运行，且与标准 HS256 JWT 完全兼容。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import Depends, Header

from app.common.exceptions import AppException
from app.core.config import get_settings
from app.infra.db import session_scope
from app.infra.tables import User as UserRow

_PBKDF2_ITERATIONS = 120_000


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        alg, iter_str, salt, expected_hex = stored.split("$", 3)
        if alg != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("ascii"), int(iter_str)
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def create_access_token(user_id: int, username: str) -> str:
    settings = get_settings()
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user_id),
        "username": username,
        "iat": now,
        "exp": now + settings.jwt_expire_minutes * 60,
    }
    h = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h}.{p}".encode("ascii")
    sig = hmac.new(settings.jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h}.{p}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        h_b64, p_b64, sig_b64 = token.split(".", 2)
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected = hmac.new(settings.jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64url_decode(sig_b64)):
            raise ValueError("invalid signature")
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("token expired")
        return payload
    except Exception as exc:
        raise AppException("登录已过期或无效，请重新登录", code=40100, status_code=401) from exc


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def get_current_user(authorization: str | None = Header(default=None)) -> UserRow:
    """强制鉴权依赖：返回当前未删除的用户 ORM 对象。"""
    token = _extract_bearer(authorization)
    if not token:
        raise AppException("请先登录", code=40100, status_code=401)
    payload = decode_access_token(token)
    user_id = int(payload["sub"])
    with session_scope() as session:
        user = session.get(UserRow, user_id)
        if user is None or user.is_deleted:
            raise AppException("用户不存在或已注销", code=40100, status_code=401)
        session.expunge(user)
        return user


def get_optional_user(authorization: str | None = Header(default=None)) -> UserRow | None:
    """可选鉴权依赖：无 token 返回 None；有 token 则校验。"""
    token = _extract_bearer(authorization)
    if not token:
        return None
    return get_current_user(authorization)
