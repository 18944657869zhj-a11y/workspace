"""分层划分 train/val/test = 8/1/1。不依赖 sklearn，方便主环境直接跑。"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "augmented.jsonl"
SEED = 42


def _write(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def main() -> None:
    rows = [json.loads(line) for line in SRC.read_text(encoding="utf-8").splitlines() if line.strip()]
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[str(row["label"])].append(row)
    rng = random.Random(SEED)
    train, val, test = [], [], []
    for items in grouped.values():
        rng.shuffle(items)
        n = len(items)
        n_test = max(1, n // 10)
        n_val = max(1, n // 10)
        test.extend(items[:n_test])
        val.extend(items[n_test : n_test + n_val])
        train.extend(items[n_test + n_val :])
    data = ROOT / "data"
    _write(data / "train.jsonl", train)
    _write(data / "val.jsonl", val)
    _write(data / "test.jsonl", test)
    print(f"train={len(train)} val={len(val)} test={len(test)}")


if __name__ == "__main__":
    main()
