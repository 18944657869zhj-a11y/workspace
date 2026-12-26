"""全站 Agent 并发闸门：与 Redis 每用户频率限流独立。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.core.config import get_settings


class AgentConcurrencyLimiter:
    """按当前事件循环惰性创建 Semaphore，避免测试多次 asyncio.run 绑错 loop。"""

    def __init__(self) -> None:
        self._sem: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._sem is None or self._loop is not loop:
            self._sem = asyncio.Semaphore(get_settings().agent_max_concurrency)
            self._loop = loop
        return self._sem

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[bool]:
        sem = self._semaphore()
        acquired = False
        try:
            await asyncio.wait_for(sem.acquire(), timeout=get_settings().agent_acquire_timeout_sec)
            acquired = True
            yield True
        except TimeoutError:
            yield False
        finally:
            if acquired:
                sem.release()


agent_limiter = AgentConcurrencyLimiter()
