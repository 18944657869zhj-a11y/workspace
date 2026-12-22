"""检查空文本、未知标签、同一句多个标签。"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTENTS = {item["name"] for item in json.loads((ROOT / "data" / "intents.json").read_text(encoding="utf-8"))}
SRC = ROOT / "data" / "augmented.jsonl"


def main() -> None:
    rows = [json.loads(line) for line in SRC.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_text: dict[str, set[str]] = defaultdict(set)
    errors = []
    for i, row in enumerate(rows, 1):
        text = str(row.get("text") or "").strip()
        label = str(row.get("label") or "")
        if not text:
            errors.append(f"line {i}: empty text")
        if label not in INTENTS:
            errors.append(f"line {i}: unknown label {label}")
        by_text[text].add(label)
    for text, labels in by_text.items():
        if len(labels) > 1:
            errors.append(f"conflict {text!r}: {sorted(labels)}")
    if errors:
        raise SystemExit("\n".join(errors[:50]))
    print(f"ok {len(rows)} rows, {len(by_text)} unique texts")


if __name__ == "__main__":
    main()
