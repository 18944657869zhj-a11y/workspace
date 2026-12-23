"""记忆子包：memory.py 原样保留，recall.py 负责会话摘要与长期记忆反思。"""

from __future__ import annotations

from app.agents.memory.memory import *  # noqa: F401,F403
from app.agents.memory.memory import _MAX_MESSAGES  # noqa: F401  (兼容测试访问窗口常量)
