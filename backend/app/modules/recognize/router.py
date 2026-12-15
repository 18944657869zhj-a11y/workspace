"""拍照识别食物 → 食材 + 营养成分。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile

from app.common.response import failure, success
from app.common.upload import enforce_llm_rate_limit, read_validated_image
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.recognize.schemas import ManualMealIn
from app.workflows.recognize_flow import analyze_manual, recognize_image

router = APIRouter(tags=["识别"])


@router.post("/api/recognize/food")
def recognize_food(
    image: UploadFile = File(...),
    meal_type: str = Form("lunch"),
    people_count: int = Form(1),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    """上传图片，返回识别出的食材与营养换算结果。"""
    enforce_llm_rate_limit(user.id, "vision")
    data, mime = read_validated_image(image)
    try:
        result = recognize_image(data, mime_type=mime, meal_type=meal_type, people_count=people_count)
    except RuntimeError as exc:
        return failure(50001, str(exc))
    except Exception as exc:  # noqa: BLE001
        return failure(50000, f"识别异常：{exc}")
    return success(result.model_dump(mode="json"))


@router.post("/api/recognize/manual")
def recognize_manual(payload: ManualMealIn, user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    """无图直接填：用户手填食物与克重，走同一套匹配与营养换算（不调模型，纯本地计算）。"""
    try:
        result = analyze_manual(
            payload.foods, meal_type=payload.meal_type, people_count=payload.people_count
        )
    except Exception as exc:  # noqa: BLE001
        return failure(50000, f"分析失败：{exc}")
    return success(result.model_dump(mode="json"))
