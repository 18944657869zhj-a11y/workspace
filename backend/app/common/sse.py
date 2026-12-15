"""SSE 输出工具：把生成器产出的事件按 text/event-stream 推给前端。

为什么不用 WebSocket：这是一次性的服务端推送流，SSE 只需要一个普通 POST，
前端用 fetch + ReadableStream 就能读，不用维护连接状态。

事件协议只在 【事件构造器】 里定义，生产方不再手写字典：
- stage  某个真实步骤刚跑完，name 为步骤中文名
- delta  模型生成的文本增量
- result 结构化最终结果（非流式生成类接口用）
- done   流正常结束
- error  流内异常，前端据此提示而不是只看到连接中断
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

from fastapi.responses import StreamingResponse

STAGE = "stage"
DELTA = "delta"
RESULT = "result"
DONE = "done"
ERROR = "error"

_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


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


def _frame(event: dict[str, Any]) -> str:
    """补齐标准 SSE 的 event 行，便于 curl / 通用客户端按事件名分发。"""
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


def sse(events: Iterator[dict[str, Any]]) -> StreamingResponse:
    """同步生成器版本：FastAPI 会把它放到线程池执行。"""

    def emit() -> Iterator[str]:
        try:
            for event in events:
                yield _frame(event)
        except Exception as exc:  # noqa: BLE001
            # 响应头已发出，改不了 HTTP 状态码，只能把错误当事件推给前端，避免只看到 ERR_ABORTED
            yield _frame(error_event(str(exc)))

    return StreamingResponse(emit(), media_type="text/event-stream", headers=_HEADERS)


def sse_async(events: AsyncIterator[dict[str, Any]]) -> StreamingResponse:
    """异步生成器版本：LangGraph 的 astream 走这条，不占线程池。"""

    async def emit() -> AsyncIterator[str]:
        try:
            async for event in events:
                yield _frame(event)
        except Exception as exc:  # noqa: BLE001
            yield _frame(error_event(str(exc)))

    return StreamingResponse(emit(), media_type="text/event-stream", headers=_HEADERS)
