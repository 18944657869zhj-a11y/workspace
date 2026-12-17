"""厨房助手接口：含食查查安全工作流、菜谱推荐、点餐评估与烹饪指导。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import StreamingResponse

from app.common.response import success
from app.common.sse import sse, sse_async
from app.common.upload import enforce_llm_rate_limit, read_validated_image
from app.infra.db import session_scope
from app.infra.tables import User as UserRow
from app.modules.auth.security import get_current_user
from app.modules.kitchen.schemas import RecipeReplaceIn
from app.modules.kitchen.service import KitchenService
from app.modules.profile.service import ProfileService

router = APIRouter(tags=["厨房助手"])


@router.post("/api/what-to-eat/recipes")
def what_to_eat(
    meal_type: str = Form("lunch"),
    people_count: int = Form(1),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "recipes")
    with session_scope() as session:
        data = KitchenService(session).suggest_recipes(meal_type, people_count, user_id=user.id)
    return success(data)


@router.post("/api/what-to-eat/recipes/stream")
async def what_to_eat_stream(
    meal_type: str = Form("lunch"),
    people_count: int = Form(1),
    ingredients: str = Form(""),
    skill: str = Form(""),
    followup: str = Form(""),
    thread_id: str = Form(""),
    mode: str = Form("eat"),
    dishes: int = Form(3),
    user: UserRow = Depends(get_current_user),
) -> StreamingResponse:
    enforce_llm_rate_limit(user.id, "recipes_stream")
    return sse_async(
        KitchenService.stream_recipes(
            user.id,
            meal_type,
            people_count,
            ingredients,
            skill,
            followup,
            thread_id,
            mode,
            dishes,
        )
    )


@router.post("/api/what-to-eat/recipes/replace", summary="换一道菜")
def replace_recipe(
    payload: RecipeReplaceIn,
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "recipes")
    data = KitchenService().replace_dish(
        payload.dish_name, payload.meal_type, payload.ingredients, payload.avoid, payload.reason
    )
    return success(data)


@router.post("/api/cooking/steps/stream")
def cooking_steps_stream(
    dish_name: str = Form(...),
    ingredients: str = Form(""),
    user: UserRow = Depends(get_current_user),
) -> StreamingResponse:
    enforce_llm_rate_limit(user.id, "cooking")
    return sse(KitchenService().stream_cooking_steps(dish_name, ingredients, user_id=user.id))


@router.post("/api/what-to-eat/order-check")
def order_check(
    image: UploadFile = File(...),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "vision")
    image_bytes, _ = read_validated_image(image)
    return success(KitchenService().check_menu(image_bytes))


@router.post("/api/cooking/steps")
def cooking_steps(
    dish_name: str = Form(...),
    ingredients: str = Form(""),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "cooking")
    return success(KitchenService().cooking_steps(dish_name, ingredients))


@router.post("/api/label/check", summary="食查查：配料表识别与过敏原硬拦截")
def label_check(
    image: UploadFile = File(...),
    user: UserRow = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_llm_rate_limit(user.id, "vision")
    image_bytes, _ = read_validated_image(image)
    with session_scope() as session:
        prof = ProfileService(session).get_profile(user.id)
    return success(
        KitchenService().check_label(
            image_bytes,
            user_allergens=prof["allergens"],
            user_avoid=prof["avoid_foods"],
        )
    )


@router.get("/api/blind-box")
def blind_box() -> dict[str, Any]:
    return success(KitchenService.blind_box())
