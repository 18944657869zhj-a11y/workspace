"""日志配置：独立命名空间，不干扰 uvicorn 自身的日志。

所有模块通过 get_logger(name) 取 `shanshijia.<name>` 前缀的 logger，
configure_logging 在应用启动时调用一次，重复调用幂等。
终端是 TTY 时按级别上色；同一请求的日志带同一个 rid。
"""

from __future__ import annotations

import logging
import os
import sys
from contextvars import ContextVar, Token

_ROOT_NAME = "shanshijia"
_FORMAT = "%(asctime)s | %(levelname)-7s | %(short_name)-8s | rid=%(request_id)s | %(message)s"
_REQUEST_ID: ContextVar[str] = ContextVar("request_id", default="-")
_RESET = "\033[0m"
_DIM = "\033[2m"
_LEVEL_COLOR = {
    "DEBUG": "\033[36m",
    "INFO": "\033[32m",
    "WARNING": "\033[33m",
    "ERROR": "\033[31m",
    "CRITICAL": "\033[1;31m",
}


def set_request_id(request_id: str) -> Token[str]:
    """绑定当前请求的短 rid，供后续日志共用。"""
    return _REQUEST_ID.set(request_id)


def reset_request_id(token: Token[str]) -> None:
    """请求结束时还原 rid，避免串到下一次请求。"""
    _REQUEST_ID.reset(token)


def _use_color() -> bool:
    """TTY 上色；Cursor 调试台经常不是 TTY，但仍按 VSCODE/debugpy 打开颜色。"""
    if os.environ.get("NO_COLOR"):
        return False
    if sys.stdout.isatty():
        return True
    return bool(os.environ.get("VSCODE_PID") or "debugpy" in sys.modules)


def _enable_windows_ansi() -> None:
    """让 Windows 控制台识别 ANSI 颜色；失败时退回无色输出。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        handle = ctypes.windll.kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint()
        if ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            ctypes.windll.kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:  # noqa: BLE001
        pass


def _short_name(name: str) -> str:
    for prefix in (f"{_ROOT_NAME}.", "app."):
        if name.startswith(prefix):
            return name[len(prefix) :]
    return name


class _RequestIdFilter(logging.Filter):
    """把 ContextVar 里的 rid 填进每一条 LogRecord。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _REQUEST_ID.get()
        record.short_name = _short_name(record.name)
        return True


class _NoiseFilter(logging.Filter):
    """丢掉 Langfuse / OTel 上报失败的原文，避免刷屏。"""

    def filter(self, record: logging.LogRecord) -> bool:
        return "Failed to export spans" not in record.getMessage()


class ColorFormatter(logging.Formatter):
    """TTY 下给时间、级别上色；重定向到文件或 pytest 捕获时保持纯文本。"""

    def __init__(self, *, color: bool) -> None:
        super().__init__(_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")
        self.color = color

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if not self.color:
            return text
        level_color = _LEVEL_COLOR.get(record.levelname, "")
        painted = text.replace(
            f"| {record.levelname:<7} |",
            f"| {level_color}{record.levelname:<7}{_RESET} |",
            1,
        )
        return f"{_DIM}{painted[:19]}{_RESET}{painted[19:]}"


def configure_logging(level: str = "INFO") -> None:
    """初始化应用日志（幂等）。"""
    root = logging.getLogger()
    if any(getattr(handler, "_shanshijia", False) for handler in root.handlers):
        # 已有 handler 说明初始化过，直接返回避免重复挂 handler
        return
    _enable_windows_ansi()
    handler = logging.StreamHandler(sys.stdout)
    handler._shanshijia = True  # type: ignore[attr-defined]
    handler.addFilter(_RequestIdFilter())
    handler.addFilter(_NoiseFilter())
    handler.setFormatter(ColorFormatter(color=_use_color()))
    root.addHandler(handler)
    root.setLevel(level.upper())
    # 业务 logger 冒泡到根 handler，这样 app.llm / assistant.* 也能套上同一格式
    logging.getLogger(_ROOT_NAME).propagate = True
    # 访问日志已由 log_requests 中间件输出（含耗时），关掉 uvicorn 自带的避免重复
    logging.getLogger("uvicorn.access").disabled = True
    for noisy in ("langfuse", "opentelemetry", "httpx", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """取带应用前缀的 logger，如 get_logger("main")。"""
    return logging.getLogger(f"{_ROOT_NAME}.{name}")
