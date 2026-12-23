"""本地交互预测意图。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.agents.understanding.intent_bert import predict_intent  # noqa: E402


def main() -> None:
    print("输入一句话，q 退出")
    while True:
        text = input("> ").strip()
        if text.lower() == "q":
            break
        result = predict_intent(text)
        print(result)


if __name__ == "__main__":
    main()
