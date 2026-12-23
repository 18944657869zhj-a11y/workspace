"""SSE 事件构造器：HTTP 封装走 FastAPI 官方 EventSourceResponse。

为什么不用 WebSocket：这是一次性的服务端推送流，SSE 只需要一个普通 POST，
前端用 fetch + ReadableStream 就能读，不用维护连接状态。

事件协议只在 【事件构造器】 里定义，生产方不再手写字典：
- stage  某个真实步骤刚跑完，name 为步骤中文名
- delta  模型生成的文本增量
- result 结构化最终结果（非流式生成类接口用）
- done   流正常结束
- error  流内异常，前端据此提示而不是只看到连接中断
- interrupt 写操作待用户确认，确认前不落库
"""

from __future__ import annotations

from typing import Any

# 事件 type 常量，前后端按这些字符串约定解析 SSE 事件
STAGE = "stage"
DELTA = "delta"
RESULT = "result"
DONE = "done"
ERROR = "error"
INTERRUPT = "interrupt"
# 调试用步骤事件：仅 debug_assistant 或请求 debug 时出现，默认流不含该事件
STEP = "step"


def stage_event(name: str) -> dict[str, Any]:
    """一个真实步骤完成。"""
    return {"type": STAGE, "name": name}


def delta_event(text: str) -> dict[str, Any]:
    """一段文本增量。"""
    return {"type": DELTA, "text": text}


def result_event(data: Any) -> dict[str, Any]:
    """结构化最终结果。"""
    return {"type": RESULT, "data": data}


def done_event() -> dict[str, Any]:
    """流结束标记。"""
    return {"type": DONE}


def error_event(message: str, code: int = 50000) -> dict[str, Any]:
    """流内错误；HTTP 头已发出，只能用事件告知前端。"""
    return {"type": ERROR, "code": code, "message": message}


def interrupt_event(data: Any) -> dict[str, Any]:
    """写操作待用户确认；确认前不落库。"""
    return {"type": INTERRUPT, "data": data}


def step_event(data: dict[str, Any]) -> dict[str, Any]:
    """调试步骤事件（stage/tool/card 等）；未开启调试时不会产生。"""
    return {"type": STEP, **(data or {})}
