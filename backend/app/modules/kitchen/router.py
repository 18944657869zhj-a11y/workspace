"""厨房助手接口：含食查查安全工作流、菜谱推荐、点餐评估与烹饪指导。

所有端点都经 get_current_user 鉴权并按功能维度限流；流式端点把 service 产出的事件
包成 SSE，并在流开始后以 error 事件兜底异常。
"""

from __future__ import annotations

from collections.abc import AsyncIterable, Iterable
from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.common.response import success
from app.common.sse import error_event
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


@router.post("/api/what-to-eat/recipes/stream", response_class=EventSourceResponse)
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
) -> AsyncIterable[ServerSentEvent]:
    # mode=eat/cook 与 dishes 由前端表单传入；按 recipes_stream 维度限流
    enforce_llm_rate_limit(user.id, "recipes_stream")
    try:
        async for event in KitchenService.stream_recipes(
            user.id,
            meal_type,
            people_count,
            ingredients,
            skill,
            followup,
            thread_id,
            mode,
            dishes,
        ):
            yield ServerSentEvent(data=event, event=str(event.get("type") or "message"))
    except Exception as exc:  # noqa: BLE001
        err = error_event(str(exc))
        yield ServerSentEvent(data=err, event="error")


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


@router.post("/api/cooking/steps/stream", response_class=EventSourceResponse)
def cooking_steps_stream(
    dish_name: str = Form(...),
    ingredients: str = Form(""),
    user: UserRow = Depends(get_current_user),
) -> Iterable[ServerSentEvent]:
    enforce_llm_rate_limit(user.id, "cooking")
    try:
        for event in KitchenService().stream_cooking_steps(dish_name, ingredients, user_id=user.id):
            yield ServerSentEvent(data=event, event=str(event.get("type") or "message"))
    except Exception as exc:  # noqa: BLE001
        err = error_event(str(exc))
        yield ServerSentEvent(data=err, event="error")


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
    # 从档案取过敏原与忌口注入安全工作流，避免前端可伪造的宽松参数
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
    # 纯本地随机，不耗 LLM 也不依赖登录
    return success(KitchenService.blind_box())
