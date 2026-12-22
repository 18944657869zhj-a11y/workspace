"""跑黄金集：意图 exact match + 知识问答浅检。

用法（在 backend 目录）：
  .venv\\Scripts\\python.exe -m evaluation.run
  .venv\\Scripts\\python.exe -m evaluation.run --intent-only
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.agents.intent import resolve_intent

DATA = Path(__file__).resolve().parent / "datasets"


def _load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def eval_intent() -> dict:
    rows = _load_jsonl(DATA / "assistant_intent.jsonl")
    ok = 0
    for row in rows:
        pred = resolve_intent(row["utterance"])
        if pred == row["intent"]:
            ok += 1
        else:
            print(f"  miss: {row['utterance']!r} expect={row['intent']} got={pred}")
    total = len(rows) or 1
    score = ok / total
    print(f"intent exact match: {ok}/{total} = {score:.2%}")
    return {"metric": "intent_exact", "ok": ok, "total": total, "score": score}


def eval_knowledge() -> dict:
    """需要 Milvus/LLM；失败时记 0 并继续。"""
    from app.modules.knowledge.schemas import AskIn
    from app.modules.knowledge.service import KnowledgeService

    rows = _load_jsonl(DATA / "knowledge_ask.jsonl")
    ok = 0
    for row in rows:
        try:
            data = KnowledgeService().ask(AskIn(question=row["question"], top_k=4))
        except Exception as exc:  # noqa: BLE001
            print(f"  knowledge error: {row['question']!r} -> {exc}")
            continue
        answer = data.get("answer") or ""
        sources = data.get("sources") or []
        if row.get("expect_refused_or_empty_sources"):
            if data.get("refused") or not sources:
                ok += 1
            else:
                print(f"  miss refuse: {row['question']!r}")
            continue
        must = row.get("must_contain") or []
        if all(tok in answer for tok in must) and (not row.get("expect_sources") or sources):
            ok += 1
        else:
            print(f"  miss knowledge: {row['question']!r}")
    total = len(rows) or 1
    score = ok / total
    print(f"knowledge shallow: {ok}/{total} = {score:.2%}")
    return {"metric": "knowledge_shallow", "ok": ok, "total": total, "score": score}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--intent-only", action="store_true")
    args = parser.parse_args()
    results = [eval_intent()]
    if not args.intent_only:
        results.append(eval_knowledge())
    print(json.dumps(results, ensure_ascii=False, indent=2))
    threshold = 0.8 if args.intent_only else 0.5
    return 0 if all(r["score"] >= threshold for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
