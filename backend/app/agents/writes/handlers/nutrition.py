"""营养写准备：保存周报确认卡。"""

from __future__ import annotations

from typing import Any

from app.agents.writes.messages import _card


def prepare_weekly_report(ctx: dict[str, Any]) -> dict[str, Any]:
    # 周报内容由业务工具根据当前用户数据生成，确认卡不需要模型传入营养数字。
    return _card("save_weekly_report", {})
