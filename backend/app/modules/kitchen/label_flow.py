"""label_flow：食查查 5 节点安全工作流。

extract(视觉抽取) -> normalize(国标词典归一 + 复合配料极性展开) -> allergen(过敏原/忌口硬拦截)
  |-- 命中严格禁忌 -> END（直接红色高危警示，不让模型自由发挥）
  |-- 未命中       -> evaluate(糖盐钠阈值分级) -> explain(通俗解读与辣评) -> END

关键安全设计：过敏原命中时由程序直接生成最严结论并短路图，不交给 LLM 改写；
explain 节点只允许基于既定 verdict/score 做通俗表述。提示词保持原样。
"""

from __future__ import annotations

import re
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.llm.json import invoke_structured, invoke_vision_json


class LabelExplainOut(BaseModel):
    # 仅用于让模型产出通俗解读，verdict/score 由规则节点决定，禁止模型更改
    summary: str = Field(default="", description="60 字内总结+辣评")
    advice: str = Field(default="", description="40 字内购买建议")

# 过敏原标准词 -> 同义词/别名表
# 依据 GB 7718-2011 第 4.4.3.1 条（推荐标示的致敏物质，共 a~h 八类）。
# 该条第一类是「含有麸质的谷物及其制品（如小麦、黑麦、大麦、燕麦、斯佩耳特小麦）」，
# 这里沿用用户口语里的「小麦」作键，别名覆盖同属麸质谷物的其他品种。
ALLERGEN_ALIASES: dict[str, tuple[str, ...]] = {
    "花生": ("花生", "花生仁", "花生酱", "花生油", "落花生"),
    "坚果": ("核桃", "杏仁", "腰果", "开心果", "榛子", "夏威夷果", "巴旦木", "碧根果", "松子"),
    "牛奶": ("牛奶", "牛乳", "全脂乳粉", "脱脂乳粉", "乳清蛋白", "酪蛋白", "奶油", "黄油", "炼乳", "乳制品"),
    "鸡蛋": ("鸡蛋", "蛋清粉", "全蛋粉", "蛋黄粉", "蛋黄", "鸡蛋白", "蛋液"),
    "大豆": ("大豆", "黄豆", "大豆蛋白", "豆粉", "卵磷脂", "大豆卵磷脂", "酱油"),
    "小麦": ("小麦", "小麦粉", "面粉", "麸质", "谷朊粉", "麦芽", "黑麦", "大麦", "燕麦", "斯佩耳特小麦"),
    "鱼类": ("鱼", "鱼肉", "鱼粉", "鱼油", "鳕鱼", "三文鱼", "金枪鱼"),
    "甲壳类": ("虾", "蟹", "龙虾", "虾仁", "虾粉", "蟹肉"),
    # 芝麻不在 GB 7718-2011 的八类里，按国际惯例（Codex/EU 均列为致敏原）补充
    "芝麻": ("芝麻", "白芝麻", "黑芝麻", "芝麻酱", "香油", "麻油"),
}

# 否定声明正则：用于识别「不含 / 无添加 / 零添加」等极性词，避免误报过敏
_NEGATIVE_PATTERNS = re.compile(r"(不含|无添加|零|0\s*添加|不含有)")

# 分级阈值：糖/钠的低含量界限取自 GB 28050-2011 附录 C 表 C.1；
# 高蛋白取 20% NRV（蛋白质 NRV 为 60 g）；高糖高钠为自己的分级标准，非国标
_SUGAR_LOW = 5.0  # 低糖，g/100g
_SODIUM_LOW = 120.0  # 低钠，mg/100g
_PROTEIN_HIGH = 12.0  # 高或富含蛋白质，g/100g


class LabelState(TypedDict, total=False):
    """LangGraph 共享状态：从图片输入到最终 result 逐节点累积。"""

    image_bytes: bytes
    user_allergens: list[str]
    user_avoid: list[str]
    additive_repo: Any
    raw_extract: dict[str, Any]
    ingredients: list[str]
    expanded_ingredients: list[str]
    additives: list[dict[str, Any]]
    nutrition_per_100g: dict[str, float]
    allergen_hits: list[dict[str, str]]
    avoid_hits: list[str]
    blocked: bool
    rule_risks: list[dict[str, str]]
    good_points: list[str]
    verdict: str
    score: int
    result: dict[str, Any]


def expand_compound_ingredients(raw_list: list[str]) -> list[str]:
    """展开复合配料括号附注，并判别极性：
    - 「精炼植物油（含花生）」 -> 保留原词并展开「花生」
    - 「固体饮料（不含乳制品）」 -> 跳过括号内的否定声明，不触发乳制品过敏
    """
    expanded: list[str] = []
    for raw in raw_list:
        item = str(raw).strip()
        if not item:
            continue
        # 整条就是否定声明，直接忽略
        if _NEGATIVE_PATTERNS.search(item) and "含" in item and not re.search(r"[（(]", item):
            continue
        # 去掉括号附注得到主配料名，再逐个展开正极性括号内容
        main_part = re.sub(r"[（(][^）)]*[）)]", "", item).strip()
        if main_part:
            expanded.append(main_part)
        for inner in re.findall(r"[（(]([^）)]+)[）)]", item):
            # 括号里是否定声明（如「不含乳制品」）时跳过，防止误报过敏
            if _NEGATIVE_PATTERNS.search(inner):
                continue
            cleaned = re.sub(r"^(含有|含|添加|以|及)", "", inner).strip()
            for token in re.split(r"[、,，/+\s]+", cleaned):
                t = token.strip()
                if t:
                    expanded.append(t)
    # 保序去重
    return list(dict.fromkeys(expanded))


def _match_allergens(expanded: list[str], user_allergens: list[str]) -> list[dict[str, str]]:
    # 用标准词别名表逐一子串匹配展开后的配料，seen 避免同一过敏原+配料重复上报
    hits: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for ua in user_allergens:
        ua_clean = ua.strip()
        if not ua_clean:
            continue
        aliases = ALLERGEN_ALIASES.get(ua_clean, (ua_clean,))
        for ing in expanded:
            for alias in aliases:
                if alias in ing or ua_clean in ing:
                    key = (ua_clean, ing)
                    if key not in seen:
                        seen.add(key)
                        hits.append({
                            "allergen": ua_clean,
                            "matched_ingredient": ing,
                            "level": "严格禁忌",
                        })
                    break
    return hits


def _extract_node(state: LabelState) -> LabelState:
    # 节点 1：视觉模型只做客观抽取，不评价；结果存 raw_extract 供后续节点使用
    data = invoke_vision_json(
        "你是食品包装信息抽取助手。只做客观抽取，不做主观评价。"
        "从图片中提取配料表（按出现顺序）、营养成分表（换算或标注每100g数值）。"
        "只输出 JSON："
        '{"ingredients": ["配料1", "配料2"], '
        '"nutrition_per_100g": {"energy_kj": 0, "protein_g": 0, "fat_g": 0, "carbs_g": 0, "sugar_g": 0, "sodium_mg": 0}}',
        "精确抽取这张食品包装的配料表和营养成分表。",
        state["image_bytes"],
    )
    raw_ings = data.get("ingredients") or []
    return {
        **state,
        "raw_extract": data,
        "ingredients": [str(x).strip() for x in raw_ings if str(x).strip()],
        "nutrition_per_100g": data.get("nutrition_per_100g") or {},
    }


def _normalize_node(state: LabelState) -> LabelState:
    # 节点 2：展开复合配料并查内存添加剂词典，position 是展开后配料序号（从 1 开始）
    expanded = expand_compound_ingredients(state.get("ingredients", []))
    repo = state.get("additive_repo")
    additives: list[dict[str, Any]] = []
    if repo is not None:
        for idx, ing in enumerate(expanded):
            for item in repo.match(ing):
                additives.append({
                    "name": item.name,
                    "category": item.category,
                    "risk": item.risk_level or "未知",
                    "position": idx + 1,
                })
    return {**state, "expanded_ingredients": expanded, "additives": additives}


def _allergen_node(state: LabelState) -> LabelState:
    # 节点 3：过敏原硬拦截——命中个人过敏原即短路，直接给最高危结论
    expanded = state.get("expanded_ingredients", [])
    allergen_hits = _match_allergens(expanded, state.get("user_allergens", []))
    avoid_hits: list[str] = []
    for av in state.get("user_avoid", []):
        av_c = av.strip()
        if av_c and any(av_c in ing for ing in expanded):
            avoid_hits.append(av_c)

    # 只有过敏原触发硬拦截，忌口只扣分不短路
    blocked = len(allergen_hits) > 0
    if blocked:
        names = "、".join(f"{h['allergen']}（配料含「{h['matched_ingredient']}」）" for h in allergen_hits)
        # 拦截结果由程序写死，禁止模型自由发挥弱化风险
        result = {
            "verdict": "避雷",
            "score": 1,
            "blocked": True,
            "allergen_alerts": allergen_hits,
            "avoid_alerts": avoid_hits,
            "risks": [
                {
                    "name": f"过敏原硬拦截：{h['allergen']}",
                    "level": "高",
                    "reason": f"检测到配料「{h['matched_ingredient']}」命中您的个人过敏原档案，请严格避免食用！",
                }
                for h in allergen_hits
            ],
            "good_points": [],
            "summary": f"⚠️ 安全拦截：该食品配料命中您的过敏原【{names}】，不建议购买或食用。",
            "advice": "请勿食用此产品，选择明确不含对应过敏原的替代食品。",
            "ingredients": state.get("ingredients", []),
        }
        return {**state, "allergen_hits": allergen_hits, "avoid_hits": avoid_hits, "blocked": True, "result": result}

    return {**state, "allergen_hits": [], "avoid_hits": avoid_hits, "blocked": False}


def _evaluate_node(state: LabelState) -> LabelState:
    # 节点 4：纯规则打分（满分 10），按忌口、钠/糖/蛋白/脂肪、添加剂等级加减分
    nut = state.get("nutrition_per_100g", {})
    risks: list[dict[str, str]] = []
    good_points: list[str] = []
    score = 9

    for av in state.get("avoid_hits", []):
        risks.append({"name": f"个人忌口：{av}", "level": "中", "reason": f"配料命中您设置的忌口「{av}」"})
        score -= 2

    sodium = float(nut.get("sodium_mg") or 0)
    sugar = float(nut.get("sugar_g") or 0)
    fat = float(nut.get("fat_g") or 0)
    protein = float(nut.get("protein_g") or 0)

    if sodium >= 600:
        risks.append({"name": f"高钠 ({sodium:.0f}mg/100g)", "level": "高", "reason": "每100g钠含量≥600mg，属于高钠食品"})
        score -= 2
    elif 0 < sodium <= _SODIUM_LOW:
        good_points.append(f"低钠（{sodium:.0f}mg/100g）")

    if sugar >= 15:
        risks.append({"name": f"高糖 ({sugar:.1f}g/100g)", "level": "高", "reason": "每100g含糖量≥15g，注意血糖波动"})
        score -= 2
    elif 0 < sugar <= _SUGAR_LOW:
        good_points.append(f"低糖（{sugar:.1f}g/100g）")

    if protein >= _PROTEIN_HIGH:
        good_points.append(f"蛋白质丰富（{protein:.1f}g/100g）")

    if fat >= 20:
        risks.append({"name": f"高脂肪 ({fat:.1f}g/100g)", "level": "中", "reason": "脂肪含量偏高，减脂人群需控制份量"})
        score -= 1

    high_add = [a for a in state.get("additives", []) if a["risk"] == "高"]
    mid_add = [a for a in state.get("additives", []) if a["risk"] == "中"]
    for a in high_add:
        risks.append({"name": a["name"], "level": "高", "reason": f"{a['category']}（配料第{a['position']}位），建议尽量避开"})
        score -= 2
    # 中风险添加剂最多列 3 条，避免风险列表过长
    for a in mid_add[:3]:
        risks.append({"name": a["name"], "level": "中", "reason": f"{a['category']}，适量即可"})
        score -= 1

    if not high_add and not mid_add:
        good_points.append("未检出高/中风险食品添加剂")

    score = max(1, min(10, score))
    # 有高风险添加剂时即使分数够也不能评「推荐」
    verdict = "推荐" if score >= 8 and not high_add else ("谨慎" if score >= 5 else "避雷")
    return {**state, "rule_risks": risks, "good_points": good_points, "score": score, "verdict": verdict}


def _explain_node(state: LabelState) -> LabelState:
    # 节点 5：模型只做通俗解读，score/verdict 已由规则锁定；模型失败时仍返回规则文案
    summary = f"综合评分 {state['score']}/10（{state['verdict']}）。"
    advice = "配料表整体可控，注意适量食用。" if state["verdict"] == "推荐" else "存在高糖/高钠或添加剂风险，建议控制频次与份量。"

    try:
        data = invoke_structured(
            LabelExplainOut,
            "你是食品安全顾问，只能基于给定事实做通俗解读和一句口语化辣评，禁止更改已给出的 verdict/score。",
            f"配料：{state.get('ingredients', [])}\n"
            f"规则评估：{state.get('rule_risks', [])}\n"
            f"亮点：{state.get('good_points', [])}\n"
            f"结论：{state['verdict']}（{state['score']}/10）",
            feature="label_explain",
            run_name="label.explain",
        )
        if data.summary:
            summary = str(data.summary).strip()
        if data.advice:
            advice = str(data.advice).strip()
    except Exception:  # noqa: BLE001
        pass

    return {
        **state,
        "result": {
            "verdict": state["verdict"],
            "score": state["score"],
            "blocked": False,
            "allergen_alerts": [],
            "avoid_alerts": state.get("avoid_hits", []),
            "risks": state.get("rule_risks", []),
            "good_points": state.get("good_points", []),
            "summary": summary,
            "advice": advice,
            "ingredients": state.get("ingredients", []),
        },
    }


def _route_after_allergen(state: LabelState) -> str:
    # 条件边：被过敏原拦截直接 END，否则进入规则评分
    return END if state.get("blocked") else "evaluate"


def build_label_graph() -> Any:
    # 组装 5 节点图：allergen 后接条件边，短路高危路径
    g = StateGraph(LabelState)
    g.add_node("extract", _extract_node)
    g.add_node("normalize", _normalize_node)
    g.add_node("allergen", _allergen_node)
    g.add_node("evaluate", _evaluate_node)
    g.add_node("explain", _explain_node)

    g.add_edge(START, "extract")
    g.add_edge("extract", "normalize")
    g.add_edge("normalize", "allergen")
    g.add_conditional_edges("allergen", _route_after_allergen, {END: END, "evaluate": "evaluate"})
    g.add_edge("evaluate", "explain")
    g.add_edge("explain", END)
    return g.compile()


# 编译一次并复用，避免每次请求重复构图
_label_graph = build_label_graph()


def run_label_check(
    image_bytes: bytes,
    user_allergens: list[str] | None = None,
    user_avoid: list[str] | None = None,
    additive_repo: Any = None,
) -> dict[str, Any]:
    # 入口：注入图片、个人档案与添加剂词典，返回终节点的 result 字典
    out = _label_graph.invoke({
        "image_bytes": image_bytes,
        "user_allergens": user_allergens or [],
        "user_avoid": user_avoid or [],
        "additive_repo": additive_repo,
    })
    return out["result"]
