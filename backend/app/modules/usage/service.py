"""功能使用记录业务：写入结果快照、分页查询列表与详情、逻辑删除。

所有读写都按 user_id 隔离；payload 过大时做截断保护，避免拖垮库或接口。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.common.exceptions import AppException
from app.modules.usage.repository import UsageRepository
from app.modules.usage.schemas import FEATURE_NAMES, _MAX_PAYLOAD_CHARS, UsageRecordIn


def _dump_payload(payload: dict[str, Any]) -> str:
    text = json.dumps(payload or {}, ensure_ascii=False, default=str)
    if len(text) <= _MAX_PAYLOAD_CHARS:
        return text
    # 超长结果只保留截断标记，避免把整段大文本写进数据库
    return json.dumps(
        {"truncated": True, "preview": text[:_MAX_PAYLOAD_CHARS]},
        ensure_ascii=False,
    )


def _load_payload(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"value": data}
    except Exception:
        return {}


def _iso(dt: Any) -> str | None:
    return dt.isoformat() if dt is not None else None


class UsageService:
    def __init__(self, session: Session) -> None:
        self.repo = UsageRepository(session)

    def create(self, user_id: int, payload: UsageRecordIn) -> dict[str, Any]:
        row = self.repo.create(
            user_id=user_id,
            feature_key=payload.feature_key.strip(),
            feature_name=(payload.feature_name or "").strip()
            or FEATURE_NAMES.get(payload.feature_key, payload.feature_key),
            title=(payload.title or "").strip(),
            summary=(payload.summary or "").strip(),
            payload_json=_dump_payload(payload.payload),
        )
        return self._brief(row)

    def list(
        self,
        user_id: int,
        feature_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        rows, total = self.repo.list(
            user_id=user_id,
            feature_key=feature_key or None,
            limit=max(1, min(limit, 100)),
            offset=max(0, offset),
        )
        return {
            "items": [self._brief(r) for r in rows],
            "total": total,
            "counts": self.repo.count_by_feature(user_id),
        }

    def detail(self, user_id: int, record_id: int) -> dict[str, Any]:
        row = self.repo.get_by_id(record_id, user_id)
        if row is None:
            raise AppException("使用记录不存在", code=40400, status_code=404)
        data = self._brief(row)
        data["payload"] = _load_payload(row.payload_json)
        return data

    def delete(self, user_id: int, record_id: int) -> bool:
        return self.repo.soft_delete(record_id, user_id) > 0

    @staticmethod
    def _brief(row: Any) -> dict[str, Any]:
        return {
            "id": row.id,
            "feature_key": row.feature_key,
            "feature_name": row.feature_name or FEATURE_NAMES.get(row.feature_key, row.feature_key),
            "title": row.title,
            "summary": row.summary,
            "created_at": _iso(row.created_at),
        }
