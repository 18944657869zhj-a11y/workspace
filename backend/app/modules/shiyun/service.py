"""食韵选条：语料只读、按日期稳定取一条，不入库。"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

_DATA = Path(__file__).resolve().parents[3] / "data" / "shiyun" / "recipes.json"
FIELDS = ("菜名", "原料", "做法", "出处", "时代", "原文")
# 食韵面向日常阅读，矿物药和野生保护相关条目不展示
_BLOCK = ("朱砂", "雄黄", "砒霜", "果子狸", "熊掌")


def _keep(row: dict[str, Any]) -> bool:
    if str(row.get("菜名", "")).strip() == "[注释]":
        return False
    blob = "".join(str(row.get(key, "")) for key in FIELDS)
    return not any(token in blob for token in _BLOCK)


@lru_cache(maxsize=1)
def load_items() -> tuple[dict[str, str], ...]:
    raw = json.loads(_DATA.read_text(encoding="utf-8"))
    items = tuple({key: str(row.get(key, "")) for key in FIELDS} for row in raw if _keep(row))
    if not items:
        raise RuntimeError("食韵语料为空")
    return items


def pick_index(day: date, size: int) -> int:
    digest = hashlib.sha256(day.isoformat().encode("utf-8")).hexdigest()
    return int(digest, 16) % size


class ShiyunService:
    def for_day(self, day: date) -> dict[str, Any]:
        items = load_items()
        return {"date": day.isoformat(), **items[pick_index(day, len(items))]}
