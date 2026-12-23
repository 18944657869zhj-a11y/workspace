"""查询预取兼容门面：声明式预取已迁至 skills/prefetch.py，保留旧导入口。"""

from __future__ import annotations

from app.agents.skills.prefetch import load_intent_facts

__all__ = ["load_intent_facts"]
