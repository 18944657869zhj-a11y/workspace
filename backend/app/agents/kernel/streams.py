"""流式写轮策略：由“隐藏”改为“缓冲”，判定只读本轮决策，不重算意图。"""

from __future__ import annotations

from typing import Any

from app.agents.write_detect import is_write_turn


def buffer_write_turn(decision: dict[str, Any] | None, text: str) -> bool:
    """本轮是否需要按回合缓冲文本。

    触发条件：decision.write_hint 非空 OR is_write_turn(decision.intent, text)。
    write_hint 是模型在意图判定时一并给出的写动作提示；is_write_turn 是确定性 OR 兜底。
    """
    if not isinstance(decision, dict):
        return False
    intent = str(decision.get("intent") or "")
    if not intent:
        return False
    if str(decision.get("write_hint") or "").strip():
        return True
    return is_write_turn(intent, text)
