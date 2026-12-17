"""按 source_manifest.json 重新下载官方原件到 data/raw/pdf。

默认只重下「本地已有」的那几份（相当于把坏包/半包替换成干净原件），
加 --all 才会连本地没有的一起补。只处理带 attachment_url 的条目：
GB 标准那几个官方站只有 JS 下载页，抓不到直链，本地已有文件就继续用。
下载先落到 .part 再校验「能打开 + 前 5 页有文本层」，校验不过不碰原文件。

用法（backend 目录）：
    python scripts/download_kb.py                        # 重下本地已有的
    python scripts/download_kb.py --all                  # 按 manifest 补齐全部
    python scripts/download_kb.py --only 2023_成人高血压食养指南
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf  # noqa: E402

_BACKEND = Path(__file__).resolve().parents[1]
_PDF_DIR = _BACKEND / "data" / "raw" / "pdf"
_MANIFEST = _BACKEND / "data" / "source_manifest.json"
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def check_pdf(path: Path) -> tuple[bool, str]:
    """能打开且有文本层才算可用原件；扫描件和下载损坏都过不了。"""
    try:
        with pymupdf.open(path) as document:
            if len(document) == 0:
                return False, "0 页"
            has_text = any(document[i].get_text().strip() for i in range(min(5, len(document))))
            if not has_text:
                return False, "前 5 页没有文本层（扫描件或文件损坏）"
            return True, f"{len(document)} 页"
    except Exception as exc:  # noqa: BLE001
        return False, f"打不开：{exc}"


def download(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=180) as response:
        payload = response.read()
    if not payload.startswith(b"%PDF"):
        raise RuntimeError(f"返回的不是 PDF（{len(payload)} 字节）")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    temp.write_bytes(payload)
    ok, note = check_pdf(temp)
    if not ok:
        temp.unlink(missing_ok=True)
        raise RuntimeError(note)
    temp.replace(target)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", help="只下载指定文档 id")
    parser.add_argument("--all", action="store_true", help="连本地没有的原件一起补")
    parser.add_argument("--keep", action="store_true", help="本地已有可用文件时跳过下载")
    args = parser.parse_args()

    documents = json.loads(_MANIFEST.read_text(encoding="utf-8"))["documents"]
    if args.only:
        wanted = set(args.only)
        unknown = wanted - {item["id"] for item in documents}
        if unknown:
            raise SystemExit(f"manifest 里没有这些 id：{', '.join(sorted(unknown))}")
        documents = [item for item in documents if item["id"] in wanted]

    failed: list[str] = []
    for item in documents:
        local_file = item.get("local_file")
        target = _BACKEND / local_file if local_file else _PDF_DIR / f"{item['id']}.pdf"
        if not args.all and not target.is_file():
            print(f"跳过 {item['id']}：本地没有这份原件（要补就加 --all）")
            continue
        if not item.get("attachment_url"):
            print(f"跳过 {item['id']}：官方没有直链，继续用本地文件")
            continue
        if args.keep and target.is_file() and check_pdf(target)[0]:
            print(f"保留 {target.name}")
            continue
        try:
            download(item["attachment_url"], target)
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{item['id']}: {exc}")
            print(f"FAIL {item['id']}: {exc}")
            continue
        print(f"OK   {target.name}  {target.stat().st_size // 1024} KB，{check_pdf(target)[1]}")

    if failed:
        print("\n没下下来的需要手动处理：\n  " + "\n  ".join(failed))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
