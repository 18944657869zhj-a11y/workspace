"""业务异常：业务代码只管 raise，由全局 handler 统一转成响应。"""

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
        self.message = message
        self.code = code
        self.status_code = status_code
        self.data = data
        super().__init__(message)
