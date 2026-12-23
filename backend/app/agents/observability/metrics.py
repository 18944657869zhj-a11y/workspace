"""轻量进程内指标：意图判定来源/耗时、工具命中、守卫触发与首 token 延迟。

只做聚合计数，不保存用户原话或参数值；所有写入失败静默忽略，不影响主流程。
"""

from __future__ import annotations

import threading
from collections import Counter, defaultdict
from typing import Any

_lock = threading.Lock()
_counters: Counter[str] = Counter()
_sum_ms: dict[str, float] = defaultdict(float)
_count_ms: dict[str, int] = defaultdict(int)


def record(name: str, value: int = 1) -> None:
    """计数类指标 +1/增量。"""
    try:
        with _lock:
            _counters[name] += int(value)
    except Exception:  # noqa: BLE001
        pass


def record_ms(name: str, ms: float) -> None:
    """耗时类指标：记录均值累加。"""
    try:
        with _lock:
            _sum_ms[name] += float(ms)
            _count_ms[name] += 1
    except Exception:  # noqa: BLE001
        pass


def snapshot() -> dict[str, Any]:
    """读取当前指标快照（测试/调试用）。"""
    try:
        with _lock:
            avg = {
                name: round(_sum_ms[name] / _count_ms[name], 2)
                for name in _sum_ms
                if _count_ms[name]
            }
            return {"counters": dict(_counters), "avg_ms": avg}
    except Exception:  # noqa: BLE001
        return {"counters": {}, "avg_ms": {}}


def reset() -> None:
    """清空指标（测试隔离用）。"""
    try:
        with _lock:
            _counters.clear()
            _sum_ms.clear()
            _count_ms.clear()
    except Exception:  # noqa: BLE001
        pass
