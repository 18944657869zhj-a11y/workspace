"""业务异常：业务代码只管 raise，由全局 handler 统一转成响应。

code 为业务错误码（0 表示成功、4xxxx 客户端错误、5xxxx 服务端错误），
status_code 为 HTTP 状态码；因属可预期异常，全局处理时不打印堆栈。
"""

from __future__ import annotations

from typing import Any


class AppException(Exception):
    """可预期的业务异常，不打印堆栈。"""

    def __init__(
        self,
        message: str,
        code: int = 40000,
        status_code: int = 400,
        data: Any = None,
    ) -> None:
        # message 直接展示给用户，code 进响应体，status_code 决定 HTTP 状态
        self.message = message
        self.code = code
        self.status_code = status_code
        self.data = data
        super().__init__(message)
