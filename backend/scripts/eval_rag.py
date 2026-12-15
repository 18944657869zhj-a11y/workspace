"""检索质量评测：跑固定问题集，输出 hit@1 / hit@3 / MRR。

改切分参数、换嵌入模型、调融合权重之后，先跑这个，看是变好还是变坏。

用法（在 backend 目录下）：
    python scripts/eval_rag.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag import close_vector_store, search  # noqa: E402

# (问题, 期望命中任一的小节关键词)
CASES: list[tuple[str, list[str]]] = [
    ("每天食盐吃多少合适？", ["盐油糖酒", "烹调油和盐"]),
    ("每天烹调油控制在多少？", ["烹调油和盐", "盐油糖酒"]),
    ("每天应该吃多少蔬菜水果？", ["蔬菜水果"]),
    ("每天吃多少肉和鱼？", ["鱼、禽、肉、蛋", "适量吃鱼"]),
    ("每天要喝多少水？", ["饮水"]),
    ("每天要吃多少主食？", ["谷薯类食物"]),
    ("孕妇需要重点补哪些营养素？", ["备孕和孕期"]),
    ("哺乳期饮食要注意什么？", ["哺乳期"]),
    ("80 岁老人嚼不动怎么吃？", ["高龄老年人"]),
    ("素食者怎么补蛋白？", ["素食人群"]),
    ("学龄儿童早餐和零食怎么安排？", ["学龄儿童"]),
    ("怎么看营养成分表？", ["怎么看营养成分表"]),
    ("配料表按什么顺序排列？", ["配料表怎么读"]),
    ("怎么才能每天吃够 12 种食物？", ["三餐怎么分配"]),
    ("早餐应该占全天能量多少？", ["规律进餐", "三餐怎么分配"]),
    # 慢病食养
    ("高血压平时吃饭要注意什么？", ["高血压"]),
    ("糖尿病患者进餐顺序怎么安排？", ["糖尿病"]),
    ("血脂高的人每天烹调油吃多少？", ["高脂血症"]),
    ("痛风患者能不能喝果汁？", ["高尿酸"]),
    # 食品添加剂与配料表
    ("阿斯巴甜哪些人不能吃？", ["致敏与特殊人群"]),
    ("食品添加剂是不是都有害？", ["使用原则", "零添加"]),
    ("配料表里的括号怎么读？", ["复配添加剂"]),
]


def main() -> None:
    top1 = top3 = 0
    reciprocal = 0.0
    for index, (question, expected) in enumerate(CASES, start=1):
        hits = search(question, top_k=3)
        rank = next(
            (i for i, hit in enumerate(hits, start=1) if any(key in hit.section for key in expected)),
            0,
        )
        top1 += rank == 1
        top3 += 1 <= rank <= 3
        reciprocal += 1 / rank if rank else 0
        mark = {1: "PASS", 3: "ok  "}.get(rank, "MISS")
        best = f"{hits[0].source} · {hits[0].section}" if hits else "无结果"
        print(f"{index:>2} {mark}  {question}")
        print(f"        top1: {best}")

    total = len(CASES)
    print(
        f"\n汇总：hit@1 {top1}/{total} ({top1 / total:.0%})  "
        f"hit@3 {top3}/{total} ({top3 / total:.0%})  "
        f"MRR {reciprocal / total:.3f}"
    )
    close_vector_store()


if __name__ == "__main__":
    main()
