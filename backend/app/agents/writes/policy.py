"""写链路入口判定：确认句统一口径（原 intent._ACK 与 write_detect.is_ack_confirmation 合并）。"""

from __future__ import annotations

import re

# 短确认句（确认/好的/可以…）：去掉空白和标点后整句匹配；口径取原两处超集。
_ACK = re.compile(r"^(确定|确认|好的|是的|可以|行|嗯|ok|OK|嗯嗯)$")


def is_ack_confirmation(text: str) -> bool:
    """用户短确认句（确认/好的/可以…）：没有待确认卡时要明确回绝，不让模型编失败原因。"""
    ack = re.sub(r"[\s，。！？、,.!?~～]", "", (text or "").strip())
    return bool(_ACK.fullmatch(ack))
