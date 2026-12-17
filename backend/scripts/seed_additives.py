"""添加剂词典 JSON → MySQL 导入（幂等：同名更新，不删已有行）。

词典的维护源头是 data/additives/common_additives.json，改完跑一次这个脚本同步到库；
运行时由 app/modules/additive/repository.py 启动时整表读进内存。

用法（backend 目录）：
    python scripts/seed_additives.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.infra.db import init_db, session_scope  # noqa: E402
from app.infra.tables import Additive  # noqa: E402
from app.modules.additive.repository import _DEFAULT_DATA_PATH  # noqa: E402


def main() -> None:
    init_db()
    data = json.loads(_DEFAULT_DATA_PATH.read_text(encoding="utf-8"))
    created = updated = 0
    with session_scope() as session:
        existing = {row.name: row for row in session.scalars(select(Additive)).all()}
        for item in data:
            row = existing.get(item["name"])
            if row is None:
                session.add(
                    Additive(
                        name=item["name"],
                        aliases=json.dumps(item.get("aliases") or [], ensure_ascii=False),
                        category=item["category"],
                        risk_level=item.get("risk_level"),
                        note=item.get("note", ""),
                        source=item.get("source", "GB 2760-2024"),
                    )
                )
                created += 1
            else:
                row.aliases = json.dumps(item.get("aliases") or [], ensure_ascii=False)
                row.category = item["category"]
                row.risk_level = item.get("risk_level")
                row.note = item.get("note", "")
                row.is_deleted = False
                updated += 1
    print(f"导入完成：新增 {created} 条，更新 {updated} 条，来源 {_DEFAULT_DATA_PATH.name}")


if __name__ == "__main__":
    main()
