"""写入动作名与确认卡文案：单一来源已迁至 writes/contract.py，本文件只保留兼容导出。"""

from __future__ import annotations

from app.agents.writes.contract import WRITE_LABELS, WRITE_TOOLS

__all__ = ["WRITE_TOOLS", "WRITE_LABELS"]
