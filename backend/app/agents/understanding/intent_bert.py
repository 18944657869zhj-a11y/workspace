"""BERT 意图预测。依赖或模型缺失时返回 None，由 resolver 走后续语义通道。"""

# understanding.resolver 在硬边界之后调用本模块；这里只给候选先验，不直接选择图节点或调用业务工具。
# 本地模型是可选加速/分类通道，任何加载或输入不可用的情况都必须让主对话仍能走后续通道。
from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger("assistant.intent")

# 文件在 backend/app/agents/understanding/ 下：parents[3]=backend/，训练产物在 backend/training/intent。
_ROOT = Path(__file__).resolve().parents[3] / "training" / "intent"
# 模型与标签映射都放在 backend/training/intent，运行时不从网络下载，也不要求训练目录进入图状态。
_MODEL_DIR = _ROOT / "saved_model"
_MAP_FILE = _ROOT / "data" / "label_mapping.json"
# 超过 48 token 的输入会截断，分类只看开头；完整字段抽取由后续写流程负责。
MAX_LEN = 48
# 低于此置信度不采信 BERT，避免弱预测覆盖更有解释性的规则或结构化 LLM 路由。
MIN_CONFIDENCE = 0.85


@lru_cache
def _bundle() -> dict[str, Any] | None:
    # 缓存包括 None 结果，避免每轮重复检测文件和导入可选依赖；运行中补齐模型后需重新建立进程缓存。
    config_file = _MODEL_DIR / "config.json"
    if not config_file.exists():
        logger.warning("BERT 意图模型未就绪（缺少 saved_model/config.json），路由回退 BERT 之后通道")
        return None
    try:
        # torch/transformers 是可选重依赖，只有模型包存在时才导入，轻量部署无需承担启动成本。
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
    except Exception as exc:  # noqa: BLE001
        logger.warning("未安装 intent 依赖，路由回退 BERT 之后通道：%s", exc)
        return None
    # 标签映射优先读 label_mapping.json；缺失时回退到 saved_model/config.json 自带的 id2label
    # （训练产物里已写死标签，无需再依赖额外的 data/label_mapping.json，该文件被 .gitignore 忽略）。
    mapping_file = _MAP_FILE if _MAP_FILE.exists() else config_file
    try:
        mapping = json.loads(mapping_file.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("BERT 标签映射读取失败，路由回退 BERT 之后通道：%s", exc)
        return None
    raw_id2label = mapping.get("id2label") if isinstance(mapping, dict) else None
    if not raw_id2label:
        logger.warning("BERT 意图模型未就绪（缺少 id2label 标签映射），路由回退 BERT 之后通道")
        return None
    # JSON 对象键只能是字符串，还原成整数后才能用 argmax 的下标查标签。
    id2label = {int(k): v for k, v in raw_id2label.items()}
    try:
        # local_files_only 禁止启动或首轮请求访问模型仓库，保证分类延迟和离线行为可预测。
        tokenizer = AutoTokenizer.from_pretrained(str(_MODEL_DIR), local_files_only=True)
        model = AutoModelForSequenceClassification.from_pretrained(str(_MODEL_DIR), local_files_only=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("BERT 意图模型加载失败，路由回退 BERT 之后通道：%s", exc)
        return None
    # eval 关闭训练期随机层；device 与模型一起缓存，后续每轮只迁移本轮张量。
    model.eval()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model.to(device)
    return {"torch": torch, "tokenizer": tokenizer, "model": model, "id2label": id2label, "device": device}


def warmup_bert() -> bool:
    """启动时加载意图模型并跑一次空预测，避免首轮对话再冷启动。"""
    # 返回值供启动流程观测可用性，不让可选模型缺失阻断整个 FastAPI 服务。
    if _bundle() is None:
        return False
    # 用固定短句触发分词、张量迁移和首次前向计算，把这些一次性成本移出用户请求。
    predict_intent("今天吃什么")
    logger.info("BERT 意图模型已热启动")
    return True


def predict_intent(text: str) -> dict[str, Any] | None:
    # 返回 intent/confidence/source 供总路由做阈值判断；空白输入和模型不可用统一返回 None。
    bundle = _bundle()
    if bundle is None or not (text or "").strip():
        return None
    torch = bundle["torch"]
    encoding = bundle["tokenizer"](
        text,
        truncation=True,
        padding="max_length",
        max_length=MAX_LEN,
        return_tensors="pt",
    )
    # 只显式迁移模型前向需要的两个张量，避免把分词器附带的其它字段误传给当前模型。
    input_ids = encoding["input_ids"].to(bundle["device"])
    attention_mask = encoding["attention_mask"].to(bundle["device"])
    with torch.no_grad():
        # 推理不构建梯度图，降低内存占用；softmax 置信度与标签下标来自同一次前向结果。
        logits = bundle["model"](input_ids=input_ids, attention_mask=attention_mask).logits
        probs = torch.softmax(logits, dim=1)[0]
        idx = int(torch.argmax(probs).item())
        conf = float(probs[idx].item())
    return {
        # source 让调用方和观测日志能区分本地模型与规则/LLM 的分类来源。
        "intent": bundle["id2label"][idx],
        "confidence": conf,
        "source": "bert",
    }
