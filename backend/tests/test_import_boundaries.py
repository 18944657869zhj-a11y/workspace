"""依赖闸门：防止环依赖与 agents→modules 回流。

规则：
- agents/* 不得 import modules.*（工具由 modules 注入）
- agents/* 可以 import app.tools.draft 这类双方共用的适配函数
- 叶子模块的 service/repository 不得 import 编排模块
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

ORCHESTRATORS = frozenset({"kitchen", "assistant", "meal_plan", "nutrition"})
LEAVES = frozenset(
    {
        "fridge",
        "meals",
        "profile",
        "ingredient",
        "additive",
        "recognize",
        "auth",
        "knowledge",
        "shiyun",
    }
)


def _iter_py(root: Path):
    for path in root.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        yield path


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return found


def test_agents_must_not_import_modules() -> None:
    offenders: list[str] = []
    base = APP / "agents"
    if not base.exists():
        return
    for path in _iter_py(base):
        for mod in _imported_modules(path):
            if mod == "app.modules" or mod.startswith("app.modules."):
                offenders.append(f"{path.relative_to(APP)} → {mod}")
    assert not offenders, "agents/* 禁止 import modules：\n" + "\n".join(offenders)


def test_leaf_services_must_not_import_orchestrators() -> None:
    """叶子模块仅 service/repository 受限；router 可装配编排 Service。"""
    offenders: list[str] = []
    for leaf in LEAVES:
        for path in _iter_py(APP / "modules" / leaf):
            if path.name not in ("service.py", "repository.py"):
                continue
            for mod in _imported_modules(path):
                for orch in ORCHESTRATORS:
                    prefix = f"app.modules.{orch}"
                    if mod == prefix or mod.startswith(prefix + "."):
                        offenders.append(f"{path.relative_to(APP)} → {mod}")
    assert not offenders, "叶子 service/repository 禁止依赖编排模块：\n" + "\n".join(
        offenders
    )
