"""日志配置：独立命名空间，不干扰 uvicorn 自身的日志。"""

from __future__ import annotations

import logging
import sys

_ROOT_NAME = "shanshijia"
_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"


def configure_logging(level: str = "INFO") -> None:
    """初始化应用日志（幂等）。"""
    root = logging.getLogger(_ROOT_NAME)
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    root.addHandler(handler)
    root.setLevel(level.upper())
    root.propagate = False
    # 访问日志已由 log_requests 中间件输出（含耗时），关掉 uvicorn 自带的避免重复
    logging.getLogger("uvicorn.access").disabled = True


def get_logger(name: str) -> logging.Logger:
    """取带应用前缀的 logger，如 get_logger("main")。"""
    return logging.getLogger(f"{_ROOT_NAME}.{name}")
