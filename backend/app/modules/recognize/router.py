"""拍照识别食物 → 食材 + 营养成分。

两个端点只做鉴权、限流、图片校验和错误包装，识别与换算委托给 RecognizeService；
RuntimeError 用 50001 返回可读的识别失败原因，其他异常统一 50000。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile

from app.common.response import failure, success
from app.common.upload import enforce_llm_rate_limit, read_validated_image
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.recognize.schemas import ManualMealIn
from app.modules.recognize.service import RecognizeService

router = APIRouter(tags=["识别"])


@router.post("/api/recognize/food")
def recognize_food(
    image: UploadFile = File(...),
    meal_type: str = Form("lunch"),
    people_count: int = Form(1),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "vision")
    data, mime = read_validated_image(image)
    try:
        result = RecognizeService.recognize_food(
            data, mime_type=mime, meal_type=meal_type, people_count=people_count
        )
    except RuntimeError as exc:
        # 识别链路抛出的可读错误单独给 50001 错误码
        return failure(50001, str(exc))
    except Exception as exc:  # noqa: BLE001
        return failure(50000, f"识别异常：{exc}")
    return success(result.model_dump(mode="json"))


@router.post("/api/recognize/manual")
def recognize_manual(payload: ManualMealIn, user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    try:
        result = RecognizeService.analyze_manual_meal(
            payload.foods, meal_type=payload.meal_type, people_count=payload.people_count
        )
    except Exception as exc:  # noqa: BLE001
        return failure(50000, f"分析失败：{exc}")
    return success(result.model_dump(mode="json"))
