"""单次助手调用的工具与状态上下文（原 call_ctx.py）。"""

# upstream runtime 在跑图前绑定，预取、agent_model/agent_tools 与 guarded 写工具在执行期间读取。
# ContextVar 让并发请求各自持有绑定，避免把用户 id 或数据库会话工具放进进程级全局变量。
from __future__ import annotations

from contextvars import ContextVar
from typing import Any

# 本轮绑定的工具列表；agent_model/agent_tools 和写守卫都从这里取真实会话工具
_TOOLS: ContextVar[list[Any]] = ContextVar("assistant_tools", default=[])
# 本轮图状态：user_id / session_id / intent 等，写流程对账要用
_STATE: ContextVar[dict[str, Any]] = ContextVar("assistant_state", default={})


def bind_call(*, tools: list[Any] | None = None, state: dict[str, Any] | None = None) -> None:
    """绑定本轮工具和/或状态。只传其中一项时，另一项保持原值。"""
    if tools is not None:
        # 复制容器以隔离调用方后续增删；工具对象本身仍是本轮请求创建的实例。
        _TOOLS.set(list(tools))
    if state is not None:
        # 状态快照供工具注入 user_id/session_id，避免工具反向依赖父图节点。
        _STATE.set(dict(state))


def current_tools() -> list[Any]:
    """取出本轮已绑定工具；未绑定时返回空列表。"""
    return list(_TOOLS.get() or [])


def current_state() -> dict[str, Any]:
    """取出本轮已绑定状态；未绑定时返回空字典。"""
    return dict(_STATE.get() or {})
