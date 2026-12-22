"""食品添加剂词典存取：DB 存、内存查。

和食材库同一套策略（见 app/modules/ingredient/repository.py）：
只读参考数据、量小，启动时全量载入内存，识别时一次 SQL 都不发；
DB 的价值在于存储与维护，读不到就回落 JSON，保证服务可用。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

# 数据库不可用或表为空时的兜底词典路径（相对本文件向上三层到后端根目录）
_DEFAULT_DATA_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "additives" / "common_additives.json"
)


@dataclass(frozen=True)
class Additive:
    """一条添加剂：名称 + 别名 + 功能类别 + 风险等级。"""

    # name 为标准名，category 是功能类别（如防腐剂），risk_level 可能缺失，aliases 参与匹配
    name: str
    category: str
    risk_level: str | None = None
    aliases: tuple[str, ...] = ()
    note: str = ""

    @property
    def searchable_names(self) -> tuple[str, ...]:
        """参与匹配的全部词：标准名 + 别名。"""
        return (self.name, *self.aliases)


class AdditiveRepository:
    """内存添加剂词典，按名称/别名做子串匹配。"""

    def __init__(self, additives: list[Additive]):
        self._additives: list[Additive] = additives

    @classmethod
    def from_json(cls, path: Path | str = _DEFAULT_DATA_PATH) -> "AdditiveRepository":
        # 从随包分发的 JSON 读取全部条目；aliases 存的是列表，转成 tuple 保持不可变
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            [
                Additive(
                    name=item["name"],
                    category=item["category"],
                    risk_level=item.get("risk_level"),
                    aliases=tuple(item.get("aliases") or ()),
                    note=item.get("note", ""),
                )
                for item in data
            ]
        )

    @classmethod
    def from_db(cls) -> "AdditiveRepository":
        """从 MySQL 加载；表为空或数据库不可用时回落 JSON。"""
        from app.infra.db import session_scope
        from app.infra.tables import Additive as AdditiveRow

        try:
            with session_scope() as session:
                rows = session.scalars(
                    select(AdditiveRow).where(AdditiveRow.is_deleted.is_(False))
                ).all()
            if rows:
                return cls(
                    [
                        Additive(
                            name=row.name,
                            category=row.category,
                            risk_level=row.risk_level,
                            aliases=tuple(json.loads(row.aliases or "[]")),
                            note=row.note or "",
                        )
                        for row in rows
                    ]
                )
        except Exception:  # noqa: BLE001
            pass  # 词典不可用不能阻断识别，回落 JSON
        return cls.from_json()

    def all(self) -> list[Additive]:
        return list(self._additives)

    def match(self, text: str) -> list[Additive]:
        """返回名称或别名出现在 text 里的添加剂（配料表逐项调用）。

        只保留「最具体」的那个命中：「乳酸链球菌素」里同时能匹配到「乳酸」，
        但用户看到的是前者，若两个都报出来会重复计分。同词命中时优先取有风险评级的条目。
        """
        # best 以命中的具体词为键，记录该词对应的最具体添加剂
        best: dict[str, Additive] = {}
        for additive in self._additives:
            word = max(
                (name for name in additive.searchable_names if name in text),
                key=len,
                default=None,
            )
            if not word:
                continue
            current = best.get(word)
            if current is None or (current.risk_level is None and additive.risk_level):
                best[word] = additive
        # 命中的词被更长的命中词包含时丢弃（乙酸钠 ⊂ 脱氢乙酸钠）
        return [
            additive
            for word, additive in best.items()
            if not any(word != other and word in other for other in best)
        ]

    def __len__(self) -> int:
        return len(self._additives)


_default_repo: AdditiveRepository | None = None


def get_default_repo() -> AdditiveRepository:
    """进程内单例：首次访问时读一次库，之后一直用内存里的这份。"""
    global _default_repo
    if _default_repo is None:
        _default_repo = AdditiveRepository.from_db()
    return _default_repo
