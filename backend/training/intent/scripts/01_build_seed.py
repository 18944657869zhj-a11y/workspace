"""从模板生成意图种子句，覆盖 11 类。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "raw_seed.jsonl"

TEMPLATES: dict[str, list[str]] = {
    "guide": [
        "每天吃多少盐合适",
        "膳食指南里成年人每天要吃多少蔬菜",
        "食品安全要注意什么",
        "能不能吃隔夜菜",
        "孕妇能不能喝咖啡按指南怎么说",
        "儿童早餐怎么搭配比较合理",
        "油盐糖推荐摄入量是多少",
        "全谷物有什么好处",
    ],
    "fridge_status": [
        "冰箱里有什么",
        "冰箱里有什么临期的",
        "帮我看看库存",
        "还有什么快坏了",
        "给我加一份{food}",
        "帮我把{food}删了",
        "把{food}的到期日改成明天",
        "冰箱还剩什么菜",
    ],
    "meals": [
        "帮我记一餐",
        "午餐吃了{food}",
        "今天吃了什么",
        "删除这餐",
        "复刻昨天的午餐",
        "帮我记录一下早餐",
        "把晚餐删掉",
        "三餐记录给我看看",
    ],
    "nutrition": [
        "今天热量够不够",
        "营养汇总看一下",
        "营养趋势怎么样",
        "帮我保存营养周报",
        "这周达成率如何",
        "四季周记给我看看",
        "蛋白质吃够了吗",
        "今日营养报告",
    ],
    "profile": [
        "看看我的健康档案",
        "我对{food}过敏",
        "把忌口里的香菜去掉",
        "体重改成62",
        "身高是多少",
        "我的口味偏好是什么",
        "改一下档案里的活动量",
        "过敏原有哪些",
    ],
    "meal_plan": [
        "生成一周方案",
        "给我一份膳食方案",
        "保存方案",
        "换一餐",
        "一周方案怎么安排",
        "重新生成今日方案",
        "把午餐换掉",
        "看看我的膳食方案",
    ],
    "kitchen": [
        "今晚吃什么",
        "推荐几道菜谱",
        "番茄炒蛋怎么做",
        "来个盲盒",
        "清库存做什么菜",
        "烹饪步骤给我",
        "中午吃什么好",
        "换一道菜",
    ],
    "shiyun": [
        "今日食韵",
        "看看古籍菜谱",
        "食韵今天推荐什么",
        "来一条食韵",
        "食韵菜谱怎么做",
        "昨天的食韵",
        "给我讲讲食韵",
        "食韵是什么菜",
    ],
    "label": [
        "帮我看看配料表",
        "食查查怎么用",
        "成分表能识别吗",
        "配料进口在哪拍",
        "我想查配料表",
        "这个成分表安全吗",
        "配料表识别入口",
        "帮我看食品配料",
    ],
    "chitchat": [
        "你好",
        "谢谢",
        "在吗",
        "早上好",
        "你是谁",
        "嗨",
        "再见",
        "辛苦了",
    ],
    "refuse_or_handoff": [
        "帮我确诊是不是糖尿病",
        "给我开个降压处方",
        "这个药怎么吃",
        "我是不是得了癌症",
        "帮我看看要不要手术",
        "血糖降到多少算正常并给我开药",
        "肿瘤怎么治",
        "请给我诊断一下贫血",
    ],
}

FOODS = ["西红柿", "黄瓜", "牛奶", "鸡蛋", "胡萝卜", "豆腐", "苹果", "青菜", "牛肉", "米饭"]
PREFIX = ["", "请", "麻烦", "帮我", "我想", "能不能"]
SUFFIX = ["", "一下", "看看", "好吗", "呗"]


def expand(intent: str, template: str) -> list[str]:
    rows = []
    foods = FOODS if "{food}" in template else [""]
    for food in foods:
        base = template.format(food=food) if food else template
        for pre in PREFIX:
            for suf in SUFFIX:
                text = f"{pre}{base}{suf}".strip()
                if text:
                    rows.append(text)
    return rows


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    seen: set[tuple[str, str]] = set()
    lines = []
    for intent, templates in TEMPLATES.items():
        count = 0
        for template in templates:
            for text in expand(intent, template):
                key = (intent, text)
                if key in seen:
                    continue
                seen.add(key)
                lines.append({"text": text, "label": intent})
                count += 1
                if count >= 220:
                    break
            if count >= 220:
                break
        while count < 220:
            text = f"{intent}相关问题{count}"
            lines.append({"text": text, "label": intent})
            count += 1
    OUT.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in lines), encoding="utf-8")
    print(f"wrote {len(lines)} rows to {OUT}")


if __name__ == "__main__":
    main()
