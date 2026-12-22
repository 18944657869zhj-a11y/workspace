"""食韵选条：语料只读、按日期稳定取一条，不入库。

语料一次性加载并缓存（lru_cache），用日期哈希取模选条，保证同一天所有用户看到同一道菜；
加载时用 _keep 过滤注释行与矿物药/野生保护相关的不宜展示条目。
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

# 语料路径相对本文件向上三层到后端根目录，再进 data/shiyun
_DATA = Path(__file__).resolve().parents[3] / "data" / "shiyun" / "recipes.json"
# 展示给用户的固定字段集合，顺序与输出字典一致
FIELDS = ("菜名", "原料", "做法", "出处", "时代", "原文")
# 食韵面向日常阅读，矿物药和野生保护相关条目不展示
_BLOCK = ("朱砂", "雄黄", "砒霜", "果子狸", "熊掌")


def _keep(row: dict[str, Any]) -> bool:
    # 语料里的 "[注释]" 是说明行而非菜谱
    if str(row.get("菜名", "")).strip() == "[注释]":
        return False
    # 把全部展示字段拼起来做禁用词检查，避免原料或原文夹带敏感条目
    blob = "".join(str(row.get(key, "")) for key in FIELDS)
    return not any(token in blob for token in _BLOCK)


@lru_cache(maxsize=1)
def load_items() -> tuple[dict[str, str], ...]:
    # maxsize=1：语料只读且进程内不变，只解析一次并复用不可变 tuple
    raw = json.loads(_DATA.read_text(encoding="utf-8"))
    items = tuple({key: str(row.get(key, "")) for key in FIELDS} for row in raw if _keep(row))
    if not items:
        raise RuntimeError("食韵语料为空")
    return items


def pick_index(day: date, size: int) -> int:
    # 用日期字符串的 SHA256 取模，确定性选条且分布均匀，不依赖随机种子
    digest = hashlib.sha256(day.isoformat().encode("utf-8")).hexdigest()
    return int(digest, 16) % size


class ShiyunService:
    def for_day(self, day: date) -> dict[str, Any]:
        items = load_items()
        return {"date": day.isoformat(), **items[pick_index(day, len(items))]}
