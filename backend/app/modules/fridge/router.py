"""冰箱管家接口：库存增删查、拍照入库、临期预警与清库存菜谱。

所有端点都经 get_current_user 鉴权并把 user.id 传给服务层做数据隔离；
涉及 LLM 的识别与菜谱生成端点额外做频率限制。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile

from app.common.response import success
from app.common.upload import enforce_llm_rate_limit, read_validated_image
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.fridge.schemas import FridgeBatchDeleteIn, FridgeBatchIn, FridgeItemIn
from app.modules.fridge.service import FridgeService
from app.modules.kitchen.service import KitchenService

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


@router.post("/api/fridge/ingredients/batch", summary="确认识别结果并批量入库")
def fridge_add_batch(
    payload: FridgeBatchIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 前端展示拍照草稿并让用户确认后，才调此接口真正落库
    with session_scope() as session:
        data = FridgeService(session).add_batch(payload.items, user_id=user.id)
    return success(data)


@router.put("/api/fridge/ingredients/{item_id}", summary="编辑冰箱库存物品")
def fridge_update(
    item_id: int,
    payload: FridgeItemIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        updated = FridgeService(session).update(item_id, payload, user_id=user.id)
    return success({"success": updated})


@router.post("/api/fridge/recognize", summary="拍照识别并返回待确认草稿")
def fridge_recognize(
    image: UploadFile = File(...),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    # 视觉识别按 vision 维度限流；校验图片格式与大小，只返回草稿不写库
    enforce_llm_rate_limit(user.id, "vision")
    image_bytes, _ = read_validated_image(image)
    with session_scope() as session:
        data = FridgeService(session).recognize(image_bytes, user_id=user.id)
    return success(data)


@router.post("/api/fridge/ingredients/batch-delete", summary="批量移除冰箱库存物品")
def fridge_batch_delete(
    payload: FridgeBatchDeleteIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    with session_scope() as session:
        deleted = FridgeService(session).batch_delete(payload.ids, user_id=user.id)
    return success({"deleted": deleted})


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
    # 清库存菜谱走 KitchenService，按 recipes 维度限流
    enforce_llm_rate_limit(user.id, "recipes")
    with session_scope() as session:
        data = KitchenService(session).clear_stock_recipes(user_id=user.id)
    return success(data)
