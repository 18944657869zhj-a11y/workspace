"""检索质量评测：官方原文用例 + 表格数值用例 + 无关问题误召回。

用法（backend 目录）：
    python scripts/eval_rag.py --collection shanshijia_knowledge_v2 --no-rerank
    python scripts/eval_rag.py --collection shanshijia_knowledge_v2
    python scripts/eval_rag.py --legacy  # 旧手写语料的回归用例
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag import Hit, close_vector_store, search  # noqa: E402


@dataclass(frozen=True)
class Case:
    question: str
    sources: tuple[str, ...] = ()
    sections: tuple[str, ...] = ()
    text: tuple[str, ...] = ()  # 所有词都必须出现在同一片段，防止只命中表名

    def matches(self, hit: Hit) -> bool:
        body = hit.snippet or hit.text  # 用命中的子块判定，父块只是回填的上下文
        return (
            (not self.sources or any(key in hit.source for key in self.sources))
            and (not self.sections or any(key in hit.section for key in self.sections))
            and all(key in body for key in self.text)
        )


OFFICIAL_CASES = [
    Case("高血压患者每天食盐控制在多少？", ("高血压",), text=("5g",)),
    Case("高血压且肾功能不全，能直接补钾吗？", ("高血压",), text=("肾功能不全者补钾前应咨询医生",)),
    Case("高血压指南里谷物每份多少克？", ("高血压",), text=("谷物", "23～27")),
    Case("糖尿病患者怎么安排进餐顺序？", ("糖尿病",), text=("蔬菜",)),
    Case("高脂血症人群每天烹调油吃多少？", ("高脂血症",), text=("25",)),
    Case("肥胖人群每周减重多少比较合适？", ("肥胖",), text=("0.5",)),
    Case("食品添加剂使用要遵守什么原则？", ("GB 2760",), text=("使用原则",)),
    Case("阿斯巴甜为什么要提示苯丙酮尿症患者？", ("GB 2760",), text=("苯丙酮尿症",)),
    Case("预包装食品配料表按什么顺序排列？", ("GB7718",), text=("递减",)),
    Case("预包装食品营养标签要标什么？", ("GB 28050",), text=("营养成分表",)),
]

LEGACY_CASES = [
    Case("每天食盐吃多少合适？", sections=("盐油糖酒", "烹调油和盐")),
    Case("每天烹调油控制在多少？", sections=("烹调油和盐", "盐油糖酒")),
    Case("每天应该吃多少蔬菜水果？", sections=("蔬菜水果",)),
    Case("每天吃多少肉和鱼？", sections=("鱼、禽、肉、蛋", "适量吃鱼")),
    Case("每天要喝多少水？", sections=("饮水",)),
    Case("每天要吃多少主食？", sections=("谷薯类食物",)),
    Case("孕妇需要重点补哪些营养素？", sections=("备孕和孕期",)),
    Case("哺乳期饮食要注意什么？", sections=("哺乳期",)),
    Case("80 岁老人嚼不动怎么吃？", sections=("高龄老年人",)),
    Case("素食者怎么补蛋白？", sections=("素食人群",)),
    Case("学龄儿童早餐和零食怎么安排？", sections=("学龄儿童",)),
    Case("怎么看营养成分表？", sections=("怎么看营养成分表",)),
    Case("配料表按什么顺序排列？", sections=("配料表怎么读",)),
    Case("怎么才能每天吃够 12 种食物？", sections=("三餐怎么分配",)),
    Case("早餐应该占全天能量多少？", sections=("规律进餐", "三餐怎么分配")),
    Case("高血压平时吃饭要注意什么？", sections=("高血压",)),
    Case("糖尿病患者进餐顺序怎么安排？", sections=("糖尿病",)),
    Case("血脂高的人每天烹调油吃多少？", sections=("高脂血症",)),
    Case("痛风患者能不能喝果汁？", sections=("高尿酸",)),
    Case("阿斯巴甜哪些人不能吃？", sections=("致敏与特殊人群",)),
    Case("食品添加剂是不是都有害？", sections=("使用原则", "零添加")),
    Case("配料表里的括号怎么读？", sections=("复配添加剂",)),
]

NOISE_QUESTIONS = ["量子计算机怎么纠错？", "劳动合同纠纷如何申请仲裁？"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--collection")
    parser.add_argument("--no-rerank", action="store_true")
    parser.add_argument("--legacy", action="store_true")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    cases = LEGACY_CASES if args.legacy else OFFICIAL_CASES

    top1 = top3 = 0
    reciprocal = 0.0
    try:
        for index, case in enumerate(cases, start=1):
            hits = search(case.question, args.top_k, args.collection, use_rerank=not args.no_rerank)
            rank = next((i for i, hit in enumerate(hits, start=1) if case.matches(hit)), 0)
            top1 += rank == 1
            top3 += 1 <= rank <= 3
            reciprocal += 1 / rank if rank else 0
            mark = {1: "PASS", 3: "ok  "}.get(rank, "MISS")
            best = hits[0] if hits else None
            print(f"{index:>2} {mark}  {case.question}")
            if best:
                print(f"        top1: {best.source} · {best.section} · {best.score}")
            else:
                print("        top1: 无结果")
        for question in NOISE_QUESTIONS:
            hits = search(question, args.top_k, args.collection, use_rerank=not args.no_rerank)
            scores = [hit.score for hit in hits]
            print(f"噪声 {'FAIL' if hits else 'PASS'}  {question}  {scores}")
    finally:
        close_vector_store()

    total = len(cases)
    print(
        f"\n汇总：hit@1 {top1}/{total} ({top1 / total:.0%})  "
        f"hit@3 {top3}/{total} ({top3 / total:.0%})  "
        f"MRR {reciprocal / total:.3f}"
    )


if __name__ == "__main__":
    main()
