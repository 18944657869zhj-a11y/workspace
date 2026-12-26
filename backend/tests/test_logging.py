"""终端日志：rid、颜色开关、回合摘要。"""

from __future__ import annotations

import logging

from app.agents.observability.ledger import ledger_summary
from app.core.logging import ColorFormatter, _RequestIdFilter, _use_color, set_request_id, reset_request_id


def test_color_formatter_paints_level_only_when_enabled() -> None:
    record = logging.LogRecord("shanshijia.llm", logging.WARNING, __file__, 1, "fallback", (), None)
    _RequestIdFilter().filter(record)
    plain = ColorFormatter(color=False).format(record)
    colored = ColorFormatter(color=True).format(record)
    assert "WARNING" in plain
    assert "\033[" not in plain
    assert "\033[33m" in colored
    assert "rid=-" in plain
    assert "llm" in plain


def test_request_id_filter_uses_bound_rid() -> None:
    token = set_request_id("a3f1c0e2")
    try:
        record = logging.LogRecord("shanshijia.main", logging.INFO, __file__, 1, "GET /health", (), None)
        _RequestIdFilter().filter(record)
        text = ColorFormatter(color=False).format(record)
        assert "rid=a3f1c0e2" in text
        assert "main" in text
    finally:
        reset_request_id(token)


def test_use_color_respects_no_color(monkeypatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    assert _use_color() is False


def test_ledger_summary_is_one_line() -> None:
    line = ledger_summary(
        {
            "intent": {"value": "diet", "source": "bert"},
            "skills": {"tools": ["search_knowledge"]},
            "degraded": {"flag": False},
            "ms": {"total": 4120},
        }
    )
    assert line == "intent=diet source=bert tools=search_knowledge degraded=False 4120ms"
