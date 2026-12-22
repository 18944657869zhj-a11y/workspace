"""轻量增强：口语前后缀、语气词。不调用大模型，结果可人工审。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "raw_seed.jsonl"
OUT = ROOT / "data" / "augmented.jsonl"

TAILS = ["", "啊", "呀", "呢"]
HEADS = ["", "那个", "请问"]


def main() -> None:
    rows = [json.loads(line) for line in SRC.read_text(encoding="utf-8").splitlines() if line.strip()]
    out = []
    seen = set()
    for row in rows:
        text = str(row["text"])
        label = row["label"]
        for head in HEADS:
            for tail in TAILS:
                aug = f"{head}{text}{tail}".strip()
                key = (label, aug)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"text": aug, "label": label})
    OUT.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in out), encoding="utf-8")
    print(f"wrote {len(out)} rows to {OUT}")


if __name__ == "__main__":
    main()
