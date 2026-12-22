"""bert-base-chinese 意图分类训练。对照智链 train_bert.py，补独立 val/test 与 macro-F1。"""

from __future__ import annotations

import json
import random
from pathlib import Path

import torch
from sklearn.metrics import accuracy_score, f1_score
from torch.optim import AdamW
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModelForSequenceClassification, AutoTokenizer

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MODEL_DIR = ROOT / "saved_model"
CHAIN_BERT = Path(r"E:\hmitcast\S5\chain-cloud-agent-server\models\bert-base-chinese")
CHAIN_SAVED = Path(r"E:\hmitcast\S5\chain-cloud-agent-server\agent\categorie\saved_model")
LOCAL_BERT = ROOT / "pretrained_models" / "bert-base-chinese"
MAX_LEN = 48
BATCH_SIZE = 2
EPOCHS = 3
MAX_TRAIN_PER_CLASS = 300
LR = 2e-5
SEED = 42
FORCE_RETRAIN = False


def set_seed(seed: int = 42) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _has_weights(path: Path) -> bool:
    return (path / "config.json").exists() and (
        (path / "model.safetensors").exists() or (path / "pytorch_model.bin").exists()
    )


def pretrained_dir() -> Path:
    for path in (LOCAL_BERT, CHAIN_BERT, CHAIN_SAVED):
        if _has_weights(path):
            return path
    raise FileNotFoundError("找不到 bert-base-chinese，请放到 training/intent/pretrained_models/bert-base-chinese")


class IntentDataset(Dataset):
    def __init__(self, rows, tokenizer, label2id):
        self.rows = rows
        self.tokenizer = tokenizer
        self.label2id = label2id

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, idx):
        item = self.rows[idx]
        encoding = self.tokenizer(
            item["text"],
            truncation=True,
            padding="max_length",
            max_length=MAX_LEN,
            return_tensors="pt",
        )
        return {
            "input_ids": encoding["input_ids"].squeeze(0),
            "attention_mask": encoding["attention_mask"].squeeze(0),
            "labels": torch.tensor(self.label2id[item["label"]], dtype=torch.long),
        }


def run_epoch(model, loader, device, optimizer=None):
    train = optimizer is not None
    model.train(train)
    total_loss = 0.0
    preds, labels = [], []
    for batch in loader:
        input_ids = batch["input_ids"].to(device)
        attention_mask = batch["attention_mask"].to(device)
        y = batch["labels"].to(device)
        if train:
            optimizer.zero_grad()
        outputs = model(input_ids=input_ids, attention_mask=attention_mask, labels=y)
        if train:
            outputs.loss.backward()
            optimizer.step()
        total_loss += outputs.loss.item()
        if train and len(preds) % (BATCH_SIZE * 20) == 0:
            print(f"  step {len(preds)}/{len(loader.dataset)}", flush=True)
        if train and len(preds) % (BATCH_SIZE * 20) == 0:
            print(f"  step {len(preds)}/{len(loader.dataset)}", flush=True)
        preds.extend(torch.argmax(outputs.logits, dim=1).detach().cpu().tolist())
        labels.extend(y.detach().cpu().tolist())
    return total_loss / max(len(loader), 1), accuracy_score(labels, preds), f1_score(labels, preds, average="macro")


def main() -> None:
    set_seed(SEED)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    intents = json.loads((DATA / "intents.json").read_text(encoding="utf-8"))
    label2id = {item["name"]: i for i, item in enumerate(intents)}
    id2label = {i: name for name, i in label2id.items()}
    (DATA / "label_mapping.json").write_text(
        json.dumps({"label2id": label2id, "id2label": {str(k): v for k, v in id2label.items()}}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if (MODEL_DIR / "config.json").exists() and not FORCE_RETRAIN:
        print(f"已有模型 {MODEL_DIR}，如需重训把 FORCE_RETRAIN 设为 True")
        return
    source = pretrained_dir()
    tokenizer = AutoTokenizer.from_pretrained(str(source), local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        str(source),
        num_labels=len(label2id),
        id2label=id2label,
        label2id=label2id,
        local_files_only=True,
        ignore_mismatched_sizes=True,
    )
    model.to(device)
    train_rows = load_jsonl(DATA / "train.jsonl")
    if MAX_TRAIN_PER_CLASS:
        capped: dict[str, list] = {}
        kept = []
        for row in train_rows:
            bucket = capped.setdefault(row["label"], [])
            if len(bucket) < MAX_TRAIN_PER_CLASS:
                bucket.append(row)
                kept.append(row)
        train_rows = kept
        print(f"CPU 训练截取每类 {MAX_TRAIN_PER_CLASS} 条，实际 {len(train_rows)}")
    train_loader = DataLoader(IntentDataset(train_rows, tokenizer, label2id), batch_size=BATCH_SIZE, shuffle=True)
    val_rows = load_jsonl(DATA / "val.jsonl")[:550]
    val_loader = DataLoader(IntentDataset(val_rows, tokenizer, label2id), batch_size=BATCH_SIZE)
    optimizer = AdamW(model.parameters(), lr=LR)
    best = -1.0
    for epoch in range(EPOCHS):
        train_loss, train_acc, train_f1 = run_epoch(model, train_loader, device, optimizer)
        val_loss, val_acc, val_f1 = run_epoch(model, val_loader, device)
        print(f"epoch {epoch+1} train_f1={train_f1:.4f} val_f1={val_f1:.4f} val_acc={val_acc:.4f}")
        if val_f1 > best:
            best = val_f1
            MODEL_DIR.mkdir(parents=True, exist_ok=True)
            model.save_pretrained(MODEL_DIR)
            tokenizer.save_pretrained(MODEL_DIR)
            print(f"saved best to {MODEL_DIR}")
    print(f"best val macro-F1={best:.4f}")


if __name__ == "__main__":
    main()
