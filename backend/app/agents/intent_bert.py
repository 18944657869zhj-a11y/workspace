"""兼容导出：意图 BERT 分类器已迁至 understanding/intent_bert.py。"""
from app.agents.understanding.intent_bert import (
    MIN_CONFIDENCE,
    _bundle,
    predict_intent,
    warmup_bert,
)

__all__ = ["MIN_CONFIDENCE", "_bundle", "predict_intent", "warmup_bert"]
