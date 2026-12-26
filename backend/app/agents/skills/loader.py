"""prompt 组装：base.md 共用工具纪律 + 专科 <intent>.md，避免在代码里拼长字符串。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.agents.skills.registry import SKILL_BY_INTENT

_PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


@lru_cache
def _read(name: str) -> str:
    return (_PROMPT_DIR / name).read_text(encoding="utf-8").strip()


@lru_cache
def system_prompt(intent: str) -> str:
    """组装某专科的系统提示词；固定响应或无 prompt 文件的专科返回空串。"""
    spec = SKILL_BY_INTENT.get(intent)
    if spec is None or not spec.prompt_file:
        return ""
    base = _read("base.md")
    return _read(spec.prompt_file).replace("{base}", base).strip()

