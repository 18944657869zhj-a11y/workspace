"""人工查看/重试 failed 状态的 Outbox 任务。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.infra.outbox import list_failed, retry_failed  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Outbox 失败任务人工处理")
    sub = parser.add_subparsers(dest="cmd", required=True)
    listed = sub.add_parser("list-failed")
    listed.add_argument("--offset", type=int, default=0)
    listed.add_argument("--limit", type=int, default=50)
    retry = sub.add_parser("retry")
    retry.add_argument("--task-id", required=True)
    sub.add_parser("retry-all")
    args = parser.parse_args()
    if args.cmd == "list-failed":
        print(json.dumps(list_failed(args.offset, args.limit), ensure_ascii=False, indent=2))
        return
    if args.cmd == "retry":
        print(retry_failed(args.task_id))
        return
    print(retry_failed())


if __name__ == "__main__":
    main()
