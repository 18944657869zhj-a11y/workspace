"""从 GB 2760-2024 原文抽取添加剂清单（名称 + 功能类别），产出 JSON 草稿。

为什么不走 MinerU：GB 2760 有 264 页，超过 MinerU 的 200 页上限。
这里用 pymupdf 本地逐页取文本，按「表A.1 每个添加剂一块」的结构定位：
    添加剂中文名（可能跨行） → 英文名 → CNS号 → INS号 → 功能 xx、yy → 食品分类表格
所以规则是：找到 "CNS号" 行，往上回收中文名行，往下取 "功能" 行。

风险等级标准里没有，一律留空（NULL = 未评级），由人工后续标注。

用法（backend 目录）：
    python scripts/extract_additives.py            # 打印统计与抽样
    python scripts/extract_additives.py --write    # 覆盖写入 data/additives/gb2760_extracted.json
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pymupdf

_BACKEND = Path(__file__).resolve().parents[1]
PDF_PATH = _BACKEND / "data" / "raw" / "pdf" / "GB 2760-2024 食品安全国家标准　食品添加剂使用标准.pdf"
OUT_PATH = _BACKEND / "data" / "additives" / "gb2760_extracted.json"

_CJK = re.compile(r"[\u4e00-\u9fa5]")
# 反向回收名字时遇到的边界：表头、附录标题、数据行、页码
_STOP_PREFIX = (
    "表A", "附 录", "附录", "食品分类号", "食品名称", "最大使用量", "备注",
    "CNS", "INS", "功能", "GB2760", "GB 2760",
)
_ROW_DATA = re.compile(r"^\d{2}\.\d{2}")
_FUNC_PREFIX = re.compile(r"^功能\s*(.*)$")
_CNS_LINE = re.compile(r"^CNS\s*号")
# PDF 文本会把上一行的表格内容与添加剂名粘成一行（如「…按生产需要适量使用5'-呈味核苷酸二钠」），
# 名字永远在这几个标记之后
_NOISE_TAIL = re.compile(
    r"^(.*)(?:按生产需要适量使用|mg/kg|g/kg|表A\.2中编号为[^,，]*的食品类别除外|备注|残留量[^0-9]*)"
)
_NOISE_WORD = re.compile(r"按生产需要|食品类别除外|使用范围|残留量|食品分类号|表A|备注|g/kg|mg/kg")
_LEAD_JUNK = re.compile(r"^(?:\d+|[（(]续[)）]|表A\.\d(?:\(续\))?)")
_ALIAS_LEAD = re.compile(r"^(?:又名|包括|含|即)")


def _clean_name(raw: str) -> str:
    """剥掉粘在名字前面的表格/正文残渣，只留添加剂名本身。"""
    text = _LEAD_JUNK.sub("", raw).strip()
    matched = _NOISE_TAIL.match(text)
    if matched:
        text = text[len(matched.group(1)) :].strip()
    # 拉丁前缀（5'-、D-、β-）在 PDF 里是另一套字体，可能被甩到上一行，留下孤立符号
    return _LEAD_JUNK.sub("", text).lstrip("-'’ ").strip()


def _is_name_line(line: str) -> bool:
    """中文名行：含中文、不是表头/数据行、长度合理。"""
    if not _CJK.search(line):
        return False  # 纯英文名跳过
    if any(line.startswith(p) for p in _STOP_PREFIX):
        return False
    if _ROW_DATA.match(line) or line.isdigit():
        return False
    return len(line) <= 80


def _split_name_alias(name: str) -> tuple[str, list[str]]:
    """「D-异抗坏血酸及其钠盐(包括D-异抗坏血酸,D-异抗坏血酸钠)」→ 主名 + 别名。

    括号可能被 PDF 分页截断（「丙酸及其钠盐、钙盐(包括丙酸,丙酸钠,丙」），
    这时直接切掉没闭合的尾巴，保住主名，别让残渣混进名字里。
    """
    if "(" in name and ")" not in name:
        return name.split("(", 1)[0].strip() or name, []
    match = re.match(r"^(.*?)\((.*)\)\s*$", name)
    if not match:
        return name.rstrip(")").strip(), []
    main, inner = match.group(1).strip(), match.group(2)
    base = _ALIAS_LEAD.sub("", inner.strip())
    aliases = [
        item.strip()
        for item in re.split(r"[,，、;；]", base)
        if item.strip() and item.strip() not in main
    ]
    return main or name, aliases


def extract() -> list[dict[str, str | None]]:
    """按版面信息取行：添加剂名用黑体（HTK），表体/备注用宋体，靠字体就能排掉残渣。"""
    doc = pymupdf.open(PDF_PATH)
    lines: list[tuple[str, bool]] = []  # (文本, 是否黑体)
    for page in doc:
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = [s for s in line.get("spans", []) if s["text"].strip()]
                if not spans:
                    continue
                text = "".join(s["text"] for s in spans).strip()
                bold = any("HTK" in s["font"] for s in spans)
                lines.append((text, bold))
    doc.close()

    blocks: list[dict[str, str | None]] = []
    for index, (line, _) in enumerate(lines):
        if not _CNS_LINE.match(line):
            continue

        # 向上回收黑体行作为添加剂名（可能跨行、可能被英文名隔开）
        name_parts: list[str] = []
        cursor = index - 1
        while cursor >= 0:
            text, bold = lines[cursor]
            if bold and _is_name_line(text):
                name_parts.insert(0, text)
            elif name_parts:
                break  # 名字已收完
            elif text.startswith(("表A", "附 录")):
                break
            cursor -= 1
        if not name_parts:
            continue
        raw_name = _clean_name("".join(name_parts))
        if not raw_name or len(raw_name) < 2 or len(raw_name) > 60 or _NOISE_WORD.search(raw_name):
            continue
        name, aliases = _split_name_alias(raw_name)
        # 「红曲米,红曲红」「亚硝酸钠,亚硝酸钾」这种一条含多种物质的，拆成独立条目；
        # 只认逗号：顿号是名字的一部分（丙酸及其钠盐、钙盐），拆了反而错
        parts = [part for part in re.split(r"[,，]", name) if part.strip()]
        names = parts if len(parts) > 1 and all(len(part) >= 2 for part in parts) else [name]

        # 向下取功能：「功能 防腐剂」可能在同一行，也可能被拆成两行；
        # CNS号 本身也会被拆成好几行（CNS号 17. / 029,17. / 006），所以要留够窗口
        function = ""
        for offset, (probe, _) in enumerate(lines[index : index + 8]):
            matched = _FUNC_PREFIX.match(probe)
            if not matched:
                continue
            function = matched.group(1).strip()
            if not function:
                following = index + offset + 1
                if following < len(lines):
                    function = lines[following][0].strip()
            break
        if not function:
            continue

        blocks.extend(
            {
                "name": item,
                "aliases": aliases if item == names[0] else [],
                "category": function,
                "risk_level": None,
                "note": "",
            }
            for item in names
        )

    # 同名合并：同一添加剂在多个分页里出现时只留第一条
    merged: dict[str, dict[str, str | None]] = {}
    for item in blocks:
        merged.setdefault(str(item["name"]), item)
    return list(merged.values())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="写入 JSON 草稿")
    args = parser.parse_args()

    items = extract()
    print(f"抽到 {len(items)} 条添加剂")
    for item in items[:12]:
        print(f"  {item['name']:<24} 功能={item['category']}  别名={item['aliases']}")

    if args.write:
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUT_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n已写入 {OUT_PATH}")


if __name__ == "__main__":
    main()
