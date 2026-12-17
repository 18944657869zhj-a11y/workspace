"""入库门禁：非现行版本、空文件、没有标题结构的 Markdown 都不许进向量库。"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.build_kb import check_markdown


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "测试文档.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_current_document_with_headings_passes(tmp_path: Path) -> None:
    markdown = "# 一、前言\n\n正文。"
    assert check_markdown(_write(tmp_path, markdown), {"status": "current"}) == markdown
    # current_until_xxx 这类「现行但将被替代」的版本同样可以入库
    assert check_markdown(_write(tmp_path, markdown), {"status": "current_until_2027-03-16"}) == markdown


@pytest.mark.parametrize("status", ["upcoming", "pending_download", "deprecated"])
def test_non_current_document_is_rejected(tmp_path: Path, status: str) -> None:
    with pytest.raises(ValueError):
        check_markdown(_write(tmp_path, "# 一、前言\n\n正文。"), {"status": status})


def test_empty_markdown_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        check_markdown(_write(tmp_path, ""), {"status": "current"})


def test_markdown_without_headings_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        check_markdown(_write(tmp_path, "只有正文，没有标题。"), {"status": "current"})
