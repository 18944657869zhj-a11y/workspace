"""鉴权、档案 BMR/TDEE、食查查括号极性展开与过敏原硬拦截测试。"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app.common.exceptions import AppException
from app.modules.auth.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.modules.profile.service import compute_daily_targets
from app.modules.kitchen.label_flow import LabelExplainOut, expand_compound_ingredients, run_label_check


def test_password_hash_and_verify() -> None:
    hashed = hash_password("secret123")
    assert hashed.startswith("pbkdf2_sha256$")
    assert verify_password("secret123", hashed) is True
    assert verify_password("wrong", hashed) is False


def test_jwt_roundtrip_and_tamper() -> None:
    token = create_access_token(42, "alice")
    payload = decode_access_token(token)
    assert payload["sub"] == "42"
    assert payload["username"] == "alice"

    with pytest.raises(AppException):
        decode_access_token(token + "tampered")


def test_mifflin_st_jeor_targets() -> None:
    male_fat_loss = compute_daily_targets("male", 30, 175, 75, "light", "fat_loss")
    female_balanced = compute_daily_targets("female", 28, 165, 58, "light", "balanced")
    assert male_fat_loss["bmr"] > female_balanced["bmr"]
    assert male_fat_loss["calories"] >= 1500
    assert female_balanced["calories"] >= 1200


def test_compound_ingredient_polarity() -> None:
    raw = [
        "小麦粉",
        "精炼植物油（含花生）",
        "固体饮料（不含乳制品）",
        "白砂糖",
    ]
    expanded = expand_compound_ingredients(raw)
    assert "花生" in expanded
    assert "乳制品" not in expanded
    assert "小麦粉" in expanded


def test_label_flow_allergen_hard_block_skips_explain() -> None:
    fake_extract = {
        "ingredients": ["小麦粉", "精炼植物油（含花生）", "白砂糖"],
        "nutrition_per_100g": {"sodium_mg": 100, "sugar_g": 10, "fat_g": 5, "protein_g": 8},
    }
    with (
        patch("app.modules.kitchen.label_flow.invoke_vision_json", return_value=fake_extract),
        patch("app.modules.kitchen.label_flow.invoke_structured") as mock_explain,
    ):
        result = run_label_check(b"fake-img", user_allergens=["花生"])

    assert result["blocked"] is True
    assert result["verdict"] == "避雷"
    assert result["score"] == 1
    assert any("花生" in a["allergen"] for a in result["allergen_alerts"])
    # 硬拦截直接到 END，禁止调用生成模型做解释或软化
    mock_explain.assert_not_called()


def test_label_flow_safe_path_runs_evaluate_and_explain() -> None:
    fake_extract = {
        "ingredients": ["全麦粉", "水", "酵母", "食用盐"],
        "nutrition_per_100g": {"sodium_mg": 80, "sugar_g": 2, "fat_g": 2, "protein_g": 12},
    }
    with (
        patch("app.modules.kitchen.label_flow.invoke_vision_json", return_value=fake_extract),
        patch(
            "app.modules.kitchen.label_flow.invoke_structured",
            return_value=LabelExplainOut(summary="配料干净", advice="推荐购买"),
        ),
    ):
        result = run_label_check(b"fake-img", user_allergens=["花生"])

    assert result["blocked"] is False
    assert result["verdict"] == "推荐"
    assert result["score"] >= 8
    assert result["summary"] == "配料干净"
