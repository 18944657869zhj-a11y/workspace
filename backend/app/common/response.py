"""统一响应结构：{code, message, data}，code=0 表示成功。"""

from __future__ import annotations

from typing import Any


def success(data: Any = None, message: str = "ok") -> dict[str, Any]:
    """成功响应。"""
    return {"code": 0, "message": message, "data": data}


def failure(code: int, message: str) -> dict[str, Any]:
    """失败响应（业务错误直接用，未预期异常走全局 handler）。"""
    # data 固定为 None，错误码由调用方按业务约定传入
    return {"code": code, "message": message, "data": None}
