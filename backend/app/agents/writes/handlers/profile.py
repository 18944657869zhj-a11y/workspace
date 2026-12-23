"""档案写准备：只携带用户明确修改的字段生成确认卡。"""

from __future__ import annotations

from typing import Any

from app.agents.writes.extract import PROFILE_LISTS, PROFILE_SCALARS
from app.agents.writes.messages import _ask, _card


def _profile_args(extracted: dict[str, Any]) -> dict[str, Any]:
    # 只携带用户明确修改的字段，空值不能被解释成“清空整份档案”。
    args: dict[str, Any] = {}
    for key in PROFILE_SCALARS:
        if extracted.get(key) not in (None, ""):
            args[key] = extracted[key]
    for key in PROFILE_LISTS:
        if extracted.get(key):
            # 拷贝列表，后续确认卡编辑不会反向修改抽取结果。
            args[key] = list(extracted[key])
    return args


def prepare_patch_profile(ctx: dict[str, Any]) -> dict[str, Any]:
    args = _profile_args(ctx["extracted"])
    # 空 patch 不允许清空或覆盖档案，只追问具体字段。
    if not args:
        return _ask("请告诉我要改档案里的哪一项，以及改成什么。")
    return _card("patch_profile", args)
