"""在 test 集上报告 accuracy / macro-F1 / 每类指标，并导出易混对。"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import torch
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from transformers import AutoModelForSequenceClassification, AutoTokenizer

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MODEL_DIR = ROOT / "saved_model"
MAX_LEN = 64


def main() -> None:
    mapping = json.loads((DATA / "label_mapping.json").read_text(encoding="utf-8"))
    id2label = {int(k): v for k, v in mapping["id2label"].items()}
    rows = [json.loads(line) for line in (DATA / "test.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    tokenizer = AutoTokenizer.from_pretrained(str(MODEL_DIR), local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(str(MODEL_DIR), local_files_only=True)
    model.eval()
    preds, labels = [], []
    misses = []
    with torch.no_grad():
        for row in rows:
            encoding = tokenizer(row["text"], truncation=True, padding="max_length", max_length=MAX_LEN, return_tensors="pt")
            logits = model(**encoding).logits
            pred = id2label[int(torch.argmax(logits, dim=1).item())]
            preds.append(pred)
            labels.append(row["label"])
            if pred != row["label"]:
                misses.append((row["label"], pred, row["text"]))
    print("accuracy", accuracy_score(labels, preds))
    print("macro_f1", f1_score(labels, preds, average="macro"))
    print(classification_report(labels, preds, digits=4))
    print("confusion\n", confusion_matrix(labels, preds))
    print("confused pairs", Counter((a, b) for a, b, _ in misses).most_common(10))
    (DATA / "test_misses.jsonl").write_text(
        "".join(json.dumps({"expect": a, "got": b, "text": t}, ensure_ascii=False) + "\n" for a, b, t in misses),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
