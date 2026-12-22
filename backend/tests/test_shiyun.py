"""食韵按日期选条：稳定、字段齐全、过滤不宜展示条目。"""

from __future__ import annotations

from datetime import date

from app.modules.shiyun.service import FIELDS, ShiyunService, load_items, pick_index


def test_same_day_same_recipe() -> None:
    day = date(2026, 12, 19)
    first = ShiyunService().for_day(day)
    second = ShiyunService().for_day(day)
    assert first == second
    assert first["date"] == "2026-12-19"
    for key in FIELDS:
        assert first[key]


def test_adjacent_days_can_differ() -> None:
    a = ShiyunService().for_day(date(2026, 12, 19))
    b = ShiyunService().for_day(date(2026, 12, 20))
    assert a["菜名"] != b["菜名"] or a["原文"] != b["原文"]


def test_blocked_rows_are_excluded() -> None:
    items = load_items()
    assert 4000 < len(items) < 4923
    blob = "".join("".join(item[key] for key in FIELDS) for item in items)
    for token in ("朱砂", "雄黄", "砒霜", "果子狸", "熊掌", "[注释]"):
        assert token not in blob
    assert pick_index(date(2026, 12, 19), len(items)) < len(items)
