"""结构化输出：官方路径失败时应回落 parse_json。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import BaseModel, Field

from app.llm.json import ainvoke_structured, invoke_structured


class _Demo(BaseModel):
    name: str = Field(description="名称")


def test_invoke_structured_falls_back_to_parse_json() -> None:
    chat = MagicMock()
    chat.with_structured_output.side_effect = RuntimeError("provider no schema")
    chat.invoke.return_value = SimpleNamespace(text='{"name": "番茄"}')

    with patch("app.llm.json.get_chat_model", return_value=chat):
        out = invoke_structured(_Demo, "sys", "user", feature="test")

    assert out.name == "番茄"
    chat.with_structured_output.assert_called_once_with(_Demo)


def test_ainvoke_structured_falls_back_to_parse_json() -> None:
    chat = MagicMock()
    chat.with_structured_output.side_effect = RuntimeError("provider no schema")
    chat.ainvoke = AsyncMock(return_value=SimpleNamespace(text='{"name": "菠菜"}'))

    async def _run() -> _Demo:
        with patch("app.llm.json.get_chat_model", return_value=chat):
            return await ainvoke_structured(_Demo, "sys", "user", feature="test")

    out = asyncio.run(_run())
    assert out.name == "菠菜"
    chat.with_structured_output.assert_called_once_with(_Demo)


def test_fast_feature_uses_fast_chat_model() -> None:
    fast = MagicMock()
    slow = MagicMock()
    fast.with_structured_output.side_effect = RuntimeError("no schema")
    fast.invoke.return_value = SimpleNamespace(text='{"name": "快"}')
    slow.with_structured_output.side_effect = RuntimeError("no schema")
    slow.invoke.return_value = SimpleNamespace(text='{"name": "慢"}')

    with (
        patch("app.llm.json.get_fast_chat_model", return_value=fast),
        patch("app.llm.json.get_chat_model", return_value=slow),
    ):
        assert invoke_structured(_Demo, "sys", "user", feature="assistant_rewrite").name == "快"
        assert invoke_structured(_Demo, "sys", "user", feature="knowledge").name == "慢"
