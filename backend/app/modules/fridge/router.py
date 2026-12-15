"""冰箱管家接口：库存增删查、拍照入库、临期预警与清库存菜谱。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile

from app.common.response import success
from app.common.upload import enforce_llm_rate_limit, read_validated_image
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.fridge.schemas import FridgeItemIn
from app.modules.fridge.service import FridgeService

router = APIRouter(tags=["冰箱"])


@router.get("/api/fridge/ingredients", summary="获取我的冰箱库存")
def fridge_list(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        data = FridgeService(session).list_with_expiry(user_id=user.id)
    return success(data)


@router.get("/api/fridge/alerts", summary="获取临期与过期食材预警")
def fridge_alerts(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    with session_scope() as session:
        data = FridgeService(session).alerts(user_id=user.id)
    return success(data)


@router.post("/api/fridge/ingredients", summary="手动添加冰箱食材")
def fridge_add(
    payload: FridgeItemIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        data = FridgeService(session).add(payload, user_id=user.id)
    return success(data)


@router.post("/api/fridge/recognize", summary="拍照识别食材并批量入库")
def fridge_recognize(
    image: UploadFile = File(...),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "vision")
    image_bytes, _ = read_validated_image(image)
    with session_scope() as session:
        data = FridgeService(session).recognize_and_add(image_bytes, user_id=user.id)
    return success(data)


@router.delete("/api/fridge/ingredients/{item_id}", summary="移除冰箱食材")
def fridge_delete(
    item_id: int,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        deleted = FridgeService(session).delete(item_id, user_id=user.id)
    return success({"success": deleted})


@router.post("/api/fridge/clear-stock-recipes", summary="生成临期清库存菜谱")
def fridge_clear_stock(user: UserRow = Depends(get_current_user)) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "recipes")
    with session_scope() as session:
        data = FridgeService(session).clear_stock_recipes(user_id=user.id)
    return success(data)
