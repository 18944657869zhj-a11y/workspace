"""冰箱库存改造：识别草稿、剩菜与空保质期测试。"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.modules.fridge.schemas import FridgeItemIn
from app.modules.fridge.service import FridgeService
from app.modules.kitchen.service import KitchenService


def make_service(repo: Mock) -> FridgeService:
    service = FridgeService.__new__(FridgeService)
    service.repo = repo
    return service


def test_expiry_without_date_is_unknown() -> None:
    assert FridgeService.expiry(None) == {"days_left": None, "state": "unknown"}


def test_names_only_returns_ingredients() -> None:
    repo = Mock()
    repo.list_active.return_value = [
        SimpleNamespace(name="番茄", item_type="ingredient"),
        SimpleNamespace(name="隔夜咖喱", item_type="leftover"),
    ]

    assert make_service(repo).names(user_id=1) == ["番茄"]


@patch("app.modules.fridge.vision.invoke_vision_json")
def test_recognize_returns_editable_draft_without_persisting(mock_vision: Mock) -> None:
    mock_vision.return_value = {
        "items": [
            {
                "name": "番茄",
                "quantity": "2个",
                "item_type": "ingredient",
                "location": "冷藏",
                "category": "蔬菜",
                "shelf_life_days": 2,
            },
            {
                "name": "隔夜咖喱",
                "quantity": "1盒",
                "item_type": "leftover",
                "location": "冷藏",
                "category": "剩菜",
                "shelf_life_days": None,
            },
        ]
    }
    repo = Mock()

    data = make_service(repo).recognize(b"fake-image", user_id=1)

    assert data["count"] == 2
    assert data["items"][0]["category"] == "蔬果"
    assert data["items"][0]["expiry_date"] == (date.today() + timedelta(days=2)).isoformat()
    assert data["items"][1]["item_type"] == "leftover"
    assert data["items"][1]["expiry_date"] is None
    repo.create.assert_not_called()


def test_batch_add_update_and_delete() -> None:
    repo = Mock()
    repo.create.side_effect = [11, 12]
    repo.update.return_value = 1
    repo.soft_delete_many.return_value = 2
    service = make_service(repo)
    items = [
        FridgeItemIn(name="番茄", expiry_date=None),
        FridgeItemIn(name="隔夜咖喱", item_type="leftover", category="剩菜", expiry_date=None),
    ]

    added = service.add_batch(items, user_id=3)
    updated = service.update(11, items[0], user_id=3)
    deleted = service.batch_delete([11, 12], user_id=3)

    assert added["count"] == 2
    assert [i["id"] for i in added["added"]] == [11, 12]
    assert updated is True
    assert deleted == 2
    repo.soft_delete_many.assert_called_once_with([11, 12], user_id=3)


def test_clear_stock_lives_on_kitchen_not_fridge() -> None:
    """清库存编排归属 kitchen；fridge 不再提供该方法。"""
    assert not hasattr(FridgeService, "clear_stock_recipes")
    assert hasattr(KitchenService, "clear_stock_recipes")


@patch("app.modules.kitchen.service.suggest_recipes_sync")
@patch("app.modules.kitchen.service.build_recipe_context")
@patch("app.modules.kitchen.service.FridgeService")
def test_clear_stock_recipes_empty_when_no_urgent(
    mock_fridge_cls: Mock, mock_ctx: Mock, mock_suggest: Mock
) -> None:
    mock_fridge_cls.return_value.list_with_expiry.return_value = {
        "items": [
            {"name": "番茄", "item_type": "ingredient", "state": "fresh"},
            {"name": "隔夜饭", "item_type": "leftover", "state": "expiring"},
        ]
    }
    data = KitchenService(Mock()).clear_stock_recipes(user_id=1)

    assert data["source"] == "empty"
    mock_ctx.assert_not_called()
    mock_suggest.assert_not_called()
