"""跑黄金集：意图按类召回 + 混淆矩阵 + 写轮召回 + 知识问答浅检。

用法（在 backend 目录）：
  .venv\\Scripts\\python.exe -m evaluation.run
  .venv\\Scripts\\python.exe -m evaluation.run --intent-only
  .venv\\Scripts\\python.exe -m evaluation.run --intent-only --report evaluation/reports/intent_baseline.json

阈值与可接受混淆白名单在 evaluation/datasets/thresholds.json 中按意图类配置。
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.agents.writes.contract import WRITE_FLOWS

DATA = Path(__file__).resolve().parent / "datasets"
THRESHOLDS_FILE = DATA / "thresholds.json"


def _load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _load_thresholds() -> dict[str, Any]:
    """读取按意图类阈值配置；文件缺失时保留缺省配置，便于无配置环境运行。"""
    defaults: dict[str, Any] = {
        "default_min_recall": 0.85,
        "per_intent_min_recall": {},
        "safety_intents": ["refuse_or_handoff", "label"],
        "safety_min_recall": 1.0,
        "write_turn_min_recall": 1.0,
        "knowledge_min_score": 0.5,
        "acceptable_confusions": {},
    }
    if not THRESHOLDS_FILE.exists():
        return defaults
    data = json.loads(THRESHOLDS_FILE.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        defaults.update(data)
    return defaults


def _predict(row: dict[str, Any]) -> str:
    """预测意图：优先走阶段 2 的 resolve_turn，未落地时回落当前 resolve_intent 并带上上下文。"""
    text = str(row.get("utterance") or "")
    previous = str(row.get("previous_workflow") or "")
    draft = row.get("draft")
    try:
        from app.agents.understanding.resolver import resolve_turn  # type: ignore
    except Exception:  # noqa: BLE001
        resolve_turn = None
    if resolve_turn is not None:
        try:
            decided = resolve_turn(text, previous_workflow=previous, draft=draft)
        except TypeError:
            # 兼容尚未接受 draft 形参的 resolver 版本。
            decided = resolve_turn(text, previous_workflow=previous)
        if isinstance(decided, dict):
            return str(decided.get("intent") or "")
        return str(getattr(decided, "intent", "") or "")
    from app.agents.understanding.resolver import resolve_intent

    return str(resolve_intent(text, previous_workflow=previous or None))


def eval_intent() -> dict[str, Any]:
    rows = _load_jsonl(DATA / "assistant_intent.jsonl")
    conf = _load_thresholds()
    confusion: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    totals: dict[str, int] = defaultdict(int)
    misses: list[dict[str, str]] = []
    write_total = 0
    write_ok = 0
    for row in rows:
        expect = str(row["intent"])
        pred = _predict(row)
        totals[expect] += 1
        confusion[expect][pred] += 1
        if pred != expect:
            misses.append({"utterance": str(row["utterance"]), "expect": expect, "got": pred})
        if row.get("is_write_turn"):
            write_total += 1
            # 写轮必须判回对应写专科，才可能进入写准备/确认卡或明确追问。
            if pred == expect and pred in WRITE_FLOWS:
                write_ok += 1

    per_intent_recall: dict[str, float] = {
        intent: round(confusion[intent].get(intent, 0) / totals[intent], 4)
        for intent in sorted(totals)
    }
    safety = set(conf.get("safety_intents") or [])
    whitelist: dict[str, list[str]] = conf.get("acceptable_confusions") or {}
    unacceptable: list[dict[str, Any]] = []
    for expect, preds in confusion.items():
        for pred, count in preds.items():
            if pred == expect:
                continue
            allowed = expect not in safety and pred in (whitelist.get(expect) or [])
            if not allowed:
                unacceptable.append({"expect": expect, "got": pred, "count": count})

    per_intent_min = conf.get("per_intent_min_recall") or {}
    failed_classes: dict[str, dict[str, float]] = {}
    for intent, recall in per_intent_recall.items():
        need = float(
            conf.get("safety_min_recall", 1.0)
            if intent in safety
            else per_intent_min.get(intent, conf.get("default_min_recall", 0.85))
        )
        if recall < need:
            failed_classes[intent] = {"recall": recall, "need": need}

    write_recall = round(write_ok / write_total, 4) if write_total else 1.0
    write_need = float(conf.get("write_turn_min_recall", 1.0))
    passed = (
        not failed_classes
        and not unacceptable
        and write_recall >= write_need
        and len(rows) > 0
    )

    print(f"intent per-class recall: {json.dumps(per_intent_recall, ensure_ascii=False)}")
    print(f"write-turn recall: {write_ok}/{write_total} = {write_recall:.2%} (need {write_need:.0%})")
    for miss in misses:
        print(f"  miss: {miss['utterance']!r} expect={miss['expect']} got={miss['got']}")
    if unacceptable:
        print(f"unacceptable confusions: {json.dumps(unacceptable, ensure_ascii=False)}")
    print("intent gate:", "PASS" if passed else "FAIL")
    return {
        "metric": "intent_per_class",
        "total": len(rows),
        "per_intent_recall": per_intent_recall,
        "write_turn": {"ok": write_ok, "total": write_total, "recall": write_recall},
        "confusion": {k: dict(v) for k, v in sorted(confusion.items())},
        "acceptable_confusions": whitelist,
        "unacceptable_confusions": unacceptable,
        "failed_classes": failed_classes,
        "passed": passed,
    }


def eval_knowledge(conf: dict[str, Any]) -> dict:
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
    parser.add_argument("--report", default="", help="可选：把本次评估结果写成 JSON 文件")
    args = parser.parse_args()
    conf = _load_thresholds()
    results = [eval_intent()]
    if not args.intent_only:
        results.append(eval_knowledge(conf))
    payload = json.dumps(results, ensure_ascii=False, indent=2)
    print(payload)
    if args.report:
        path = Path(args.report)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent.parent / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload + "\n", encoding="utf-8")
    if args.intent_only:
        return 0 if results[0]["passed"] else 1
    threshold = float(conf.get("knowledge_min_score", 0.5))
    return 0 if results[0]["passed"] and results[1]["score"] >= threshold else 1


if __name__ == "__main__":
    raise SystemExit(main())
