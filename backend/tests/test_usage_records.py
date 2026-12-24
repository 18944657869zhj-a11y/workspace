"""功能使用记录与首次档案填写状态测试。"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.common.exceptions import AppException
from app.infra.db import Base
from app.infra.tables import User as UserRow
from app.modules.auth.schemas import RegisterIn
from app.modules.auth.service import AuthService
from app.modules.profile.schemas import ProfileUpdateIn
from app.modules.profile.service import ProfileService
from app.modules.usage.schemas import UsageRecordIn
from app.modules.usage.service import UsageService


def _session() -> Session:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def _user(session: Session, username: str) -> int:
    user = UserRow(username=username, password_hash="x", nickname=username)
    session.add(user)
    session.flush()
    return user.id


def test_usage_record_create_list_detail_and_delete() -> None:
    session = _session()
    uid = _user(session, "alice")
    other = _user(session, "bob")
    service = UsageService(session)

    created = service.create(
        uid,
        UsageRecordIn(
            feature_key="meal_recognize",
            title="午餐 · 识别 2 种食物",
            summary="520 kcal",
            payload={"result": {"foods": [{"name": "番茄"}, {"name": "鸡蛋"}]}},
        ),
    )
    service.create(
        uid,
        UsageRecordIn(feature_key="label_check", title="配料表解读", summary="推荐", payload={}),
    )
    service.create(other, UsageRecordIn(feature_key="blind_box", title="盲盒", payload={}))

    assert created["feature_name"] == "拍照识餐"

    listed = service.list(uid)
    assert listed["total"] == 2
    assert {it["feature_key"] for it in listed["items"]} == {"meal_recognize", "label_check"}
    assert listed["counts"] == {"meal_recognize": 1, "label_check": 1}

    filtered = service.list(uid, feature_key="label_check")
    assert filtered["total"] == 1
    assert filtered["items"][0]["title"] == "配料表解读"

    detail = service.detail(uid, created["id"])
    assert detail["payload"]["result"]["foods"][0]["name"] == "番茄"

    # 跨用户不可读、不可删
    with pytest.raises(AppException):
        service.detail(other, created["id"])
    assert service.delete(other, created["id"]) is False

    assert service.delete(uid, created["id"]) is True
    assert service.list(uid)["total"] == 1
    with pytest.raises(AppException):
        service.detail(uid, created["id"])


def test_usage_payload_truncated_when_too_large() -> None:
    session = _session()
    uid = _user(session, "big")
    service = UsageService(session)
    big_text = "x" * 200_000
    created = service.create(uid, UsageRecordIn(feature_key="what_to_eat", payload={"text": big_text}))
    detail = service.detail(uid, created["id"])
    assert detail["payload"]["truncated"] is True
    assert len(detail["payload"]["preview"]) <= 120_000


def test_new_registered_user_must_complete_profile_once() -> None:
    session = _session()
    auth = AuthService(session)
    registered = auth.register(RegisterIn(username="newbie", password="secret123", nickname="小新"))
    uid = registered["user"]["id"]
    profile_service = ProfileService(session)

    # 新注册用户初始为未完成，前端据此强制进入首次填写引导
    assert profile_service.get_profile(uid)["completed"] is False

    # 保存一次档案后标记完成，后续不再强制
    profile_service.update_profile(
        uid,
        ProfileUpdateIn(
            nickname="小新",
            gender="male",
            age=30,
            height_cm=175,
            weight_kg=70,
            activity_level="light",
            goal="fat_loss",
        ),
    )
    saved = profile_service.get_profile(uid)
    assert saved["completed"] is True
    assert saved["daily_targets"]["calories"] > 0

    # 体验账号跳过引导
    demo = auth.demo_login()
    assert ProfileService(session).get_profile(demo["user"]["id"])["completed"] is True
