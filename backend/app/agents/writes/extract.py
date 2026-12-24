"""写入抽取：从话里取字段，并对上冰箱、餐次和方案里的真实对象。"""

# 上游 write_flow 提供规则动作、当前原话和实时查询结果，本模块输出候选字段或唯一对象，不直接落库。
# 规则优先、LLM 补缺；所有名称匹配都发生在当前用户的冰箱/餐食/方案数据内，数据库 id 由真实行提供。
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from app.agents.writes.policy import (
    _MEAL_NOT_LOG,
    WriteExtract,
    is_bare_ingredient,
    write_action,
)
from app.agents.writes.contract import ADD_VERBS
from app.domain.fridge import DEFAULT_CATEGORY, INGREDIENT_CATEGORIES, LOCATIONS, normalize_fridge_category
from app.domain.ingredient_catalog import find_ingredient
from app.domain.models import Category
from app.llm.json import ainvoke_structured

# 添加动词后的短 token 作为候选食材名，标点和 20 字上限阻止整句都被当成名称。
_FRIDGE_ADD_NAME = re.compile(rf"(?:{ADD_VERBS})\s*([^\s，。！？、]{{1,20}})")
# 泛称、指代和疑问词不是可保存的食材名，必须留给上下文回看或追问。
_GENERIC_ADD_NAMES = frozenset(
    {
        "食材",
        "物品",
        "东西",
        "这个",
        "那个",
        "它",
        "这件",
        "那件",
        "这个物品",
        "那个物品",
        "这个食材",
        "那个食材",
        "一样",
        "一份",
        "什么",
        "啥",
        "哪些",
        "冰箱",
        "去",
        "来",
    }
)
# 确认、不知道等短句是上一轮记餐的续答，不应被解析成新菜名。
_MEAL_SKIP = re.compile(r"^(可以|好的|是的|确认|确定|行|不知道|不清楚)")
# 删除件数支持常见中文数字到十，未列出的表达不由该规则猜测。
_COUNT_WORD = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
# 中文餐次映射到业务枚举；英文集合同时用于校验模型抽取结果。
_MEAL_CN = {
    "早餐": "breakfast",
    "早饭": "breakfast",
    "午餐": "lunch",
    "午饭": "lunch",
    "晚餐": "dinner",
    "晚饭": "dinner",
    "加餐": "snack",
    "下午餐": "snack",
}
MEAL_EN = set(_MEAL_CN.values())
# 位置和分类使用固定枚举（见 app.domain.fridge），未识别值不能原样传入业务写工具。
# 食材库归为 OTHER 时，再用名称和别名中的豆奶特征做细分兜底。
_DOUNAI_MARKS = ("奶", "豆腐", "豆浆", "黄豆", "豆干", "奶酪")
# 标量与增量列表分开维护，档案确认参数只包含用户实际要改的字段。
PROFILE_SCALARS = ("nickname", "gender", "age", "height_cm", "weight_kg", "activity_level", "goal")
PROFILE_LISTS = (
    "allergens_add",
    "allergens_remove",
    "avoid_foods_add",
    "avoid_foods_remove",
    "preferences_add",
    "preferences_remove",
)


def fridge_quantity(raw: Any, default: str = "1") -> str:
    # 数量参数统一成正整数字符串，业务层不需要理解“0 个”或模型返回的非数字文本。
    found = re.search(r"\d+", str(raw or ""))
    if not found:
        return default
    value = int(found.group(0))
    # 0 和负数无法形成有效添加数量，守卫为 1；最终数量仍可在确认卡编辑。
    return str(value if value > 0 else 1)


def _clean_fridge_category(raw: str) -> str:
    text = (raw or "").strip()
    # 兼容模型常用的“蔬菜/水果”说法，内部统一为冰箱业务分类“蔬果”。
    if text in ("蔬菜", "水果"):
        return "蔬果"
    return text if text in INGREDIENT_CATEGORIES else ""


def catalog_fridge_category(name: str) -> str:
    try:
        # 食材目录是确定性分类来源，优先于 LLM 猜测。
        hit = find_ingredient(name)
    except Exception:  # noqa: BLE001
        # 目录不可用只放弃这一级分类，后面仍有模型和“其他”兜底。
        return ""
    if hit is None:
        return ""
    if hit.category != Category.OTHER:
        return hit.category.label
    # 名称与标准名、别名一起判断，能覆盖“豆浆”等未直接命中名称的词。
    blob = " ".join([name, hit.name, *hit.aliases])
    return "豆奶" if any(mark in blob for mark in _DOUNAI_MARKS) else DEFAULT_CATEGORY


async def infer_fridge_category(name: str, extracted: str = "") -> str:
    # 明确的非“其他”抽取值优先；“其他”会继续查目录，争取得到更精确分类。
    known = _clean_fridge_category(extracted)
    if known and known != DEFAULT_CATEGORY:
        return known
    catalog = catalog_fridge_category(name)
    if catalog:
        return catalog
    try:
        # 只有前两级都无法确定时才调用结构化模型，且本调用只产分类，不执行写入。
        data = await ainvoke_structured(
            WriteExtract,
            f"根据食材名称判断冰箱分类，只输出 category。category 只能是{'、'.join(INGREDIENT_CATEGORIES)}。",
            f"食材：{name}",
            feature="assistant_write",
            run_name="write.fridge_category",
        )
        guessed = _clean_fridge_category(str(data.category or ""))
        if guessed:
            return guessed
    except Exception:  # noqa: BLE001
        pass
    # 所有推断都失败时保留合法已知值或用“其他”，不让空分类进入确认参数。
    return known or normalize_fridge_category(extracted)


def clean_add_name(raw: str) -> str:
    # 去掉句尾方位、语气和助词，避免把“牛奶吗”保存成食材名。
    name = re.sub(r"(到冰箱|进冰箱|里|吗|呢|吧|啊|呀)$", "", (raw or "").strip())
    name = name.strip(" 的")
    # 空名和泛称不能用于创建库存，返回空串让上游发起明确追问或回看前文。
    if not name or name in _GENERIC_ADD_NAMES or name.startswith(("什么", "啥", "哪")):
        return ""
    return name


def fridge_add_name(text: str) -> str:
    """从本轮添加句取食材名；跟进句没名字时，回看前文「有牛奶吗」和裸食材名。"""
    blob = (text or "").strip()
    if not blob:
        return ""
    last = blob.splitlines()[-1]
    # 最近一行优先，避免上一轮食材名覆盖本轮明确添加对象。
    named = _FRIDGE_ADD_NAME.search(last)
    name = clean_add_name(named.group(1) if named else "")
    if name:
        return name
    asked = ""
    # “加个”之类跟进句没有名字时，从多轮拼接文本中找最近被询问的库存名称。
    for match in re.finditer(r"(?:有没有|有)\s*([^\s，。！？]{1,12})", blob):
        token = clean_add_name(match.group(1))
        if token:
            asked = token
    if asked:
        return asked
    # 多轮补答（「蛋糕」「你先加进去」「1个，明天到期」）回看各行，取最近的裸食材名。
    for line in reversed(blob.splitlines()):
        candidate = _bare_name_in_line(line)
        if candidate:
            return candidate
    return ""


def _bare_name_in_line(line: str) -> str:
    # 去掉「新增食材：」等摘要前缀后按标点切段；数量、日期等字段段不作为食材名。
    text = re.sub(r"^(?:新增|添加|写入|录入)?(?:食材|物品|食物)?[：:]\s*", "", (line or "").strip())
    for part in re.split(r"[，,；;。]", text):
        token = clean_add_name(part)
        if not token or not is_bare_ingredient(token):
            continue
        if re.search(r"(数量|到期|保质|过期|\d)", token):
            continue
        return token
    return ""


def match_fridge_item(items: list[dict[str, Any]], text: str, name: str = "") -> dict[str, Any] | None:
    # 所有匹配都只读当前库存行；返回对象携带真实 id，供后续确认卡而不是直接提交使用。
    rows = [row for row in items if row.get("name")]
    needle = (name or "").strip()
    if needle:
        # 显式名称先要求唯一完全匹配，避免“牛奶”和“鲜牛奶”因短名优先而选错。
        exact = [row for row in rows if str(row["name"]) == needle]
        if len(exact) == 1:
            return exact[0]
        fuzzy = [row for row in rows if needle in str(row["name"]) or str(row["name"]) in needle]
        # 模糊匹配只在唯一时采用，多条候选必须追问，不能替用户决定删除/修改对象。
        if len(fuzzy) == 1:
            return fuzzy[0]
    # 未显式给名称时，从原话里找库存名；长名称优先可减少短名称嵌套造成的误匹配。
    named = [row for row in rows if str(row["name"]) in (text or "")]
    if named:
        named.sort(key=lambda row: len(str(row["name"])), reverse=True)
        top = named[0]
        if sum(1 for row in named if row["name"] == top["name"]) == 1 and (
            len(named) == 1 or len(str(named[1]["name"])) < len(str(top["name"]))
        ):
            return top
        same = [row for row in named if row["name"] == top["name"]]
        if len(same) == 1 and all(str(row["name"]) in str(top["name"]) for row in named):
            return top
    # 页面“第几个”是当前 rows 展示顺序的 seq，不是数据库 id；解析后仍返回整行，由调用方取 id。
    seq = re.search(r"第\s*(\d+)\s*[个件样]", text or "")
    if seq:
        index = int(seq.group(1))
        numbered = [{**row, "seq": i} for i, row in enumerate(rows, 1)]
        hit = next((row for row in numbered if row["seq"] == index), None)
        if hit:
            return hit
    return None


def _fridge_delete_count(text: str) -> int | None:
    # 只有带“个/件/样/项”的数量才视为删除件数，避免把重量或到期日数字当成件数。
    found = re.search(r"(?:那|这)?\s*([一二两三四五六七八九十]|\d+)\s*[个件样项]", text or "")
    if not found:
        return None
    raw = found.group(1)
    return int(raw) if raw.isdigit() else _COUNT_WORD.get(raw)


def fridge_delete_state(text: str) -> str:
    blob = text or ""
    # “快过期/临期”先于“过期”判断，避免子串命中把临期误归为已过期。
    if re.search(r"(临期|快过期|快坏)", blob):
        return "expiring"
    if "过期" in blob:
        return "expired"
    return ""


def named_fridge_items(items: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    # 批量删除按名称可返回多行，因此与 match_fridge_item 的唯一对象语义分开。
    names = sorted({str(row["name"]) for row in items if row.get("name")}, key=len, reverse=True)
    taken = text or ""
    hits: list[dict[str, Any]] = []
    for name in names:
        if name and name in taken:
            hits.extend(row for row in items if str(row.get("name") or "") == name)
            # 从剩余文本移除已匹配名称，阻止较短嵌套名称在同一句话里重复计入。
            taken = taken.replace(name, " ")
    return hits


def _fridge_state_items(items: list[dict[str, Any]], state: str) -> list[dict[str, Any]]:
    # 状态筛选服务于“删掉过期的”这类集合操作，具体行仍来自实时库存。
    if state == "expired":
        return [row for row in items if row.get("state") == "expired"]
    if state == "expiring":
        return [row for row in items if row.get("state") in {"expiring", "soon"}]
    return []


def fridge_delete_ask(items: list[dict[str, Any]], reason: str) -> str:
    # 追问只列出需要用户关注的过期/临期项，帮助其纠正数量或对象，不产生删除副作用。
    rows = [row for row in items if row.get("state") in {"expired", "expiring", "soon"}]
    if not rows:
        return f"{reason}当前没有已过期或临期的食材。"
    labels = []
    for row in rows:
        mark = "已过期" if row.get("state") == "expired" else "临期"
        labels.append(f"{row.get('name')}（{mark}）")
    return f"{reason}当前这些需要确认：{'、'.join(labels)}。"


def resolve_fridge_delete(
    items: list[dict[str, Any]],
    text: str,
    *,
    state: str = "",
    count: int | None = None,
    draft_ids: list[int] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """按当前库存解析要删的条目。对不上时第二项是追问，不返回猜测结果。"""
    # 对象解析优先级：明确名称 > 状态集合 > 未完成的草稿 id > 唯一单项匹配。
    named = named_fridge_items(items, text)
    want_state = fridge_delete_state(text) or (state if state in {"expired", "expiring"} else "")
    want_count = _fridge_delete_count(text)
    # 当前话没重复数量时才继承模型/草稿 count，避免旧数量覆盖最新表达。
    if want_count is None and isinstance(count, int) and count > 0:
        want_count = count
    if named:
        hits = named
    elif want_state:
        hits = _fridge_state_items(items, want_state)
    elif draft_ids:
        # 草稿 id 只是上一轮候选，必须与当前库存重新取交集，已消失的行不会进入确认卡。
        wanted = {int(item_id) for item_id in draft_ids}
        hits = [row for row in items if row.get("id") is not None and int(row["id"]) in wanted]
    else:
        one = match_fridge_item(items, text)
        hits = [one] if one else []
    if want_count is not None and len(hits) != want_count:
        # 数量与对象集合不一致是高歧义场景，直接追问而不是截断或补足列表。
        return [], fridge_delete_ask(items, f"要删的件数是 {want_count}，和当前对上的 {len(hits)} 件不一致。")
    if not hits:
        # 空命中绝不退化为“删全部”，只返回带当前临期/过期提示的追问。
        return [], fridge_delete_ask(items, "没有找到要删的食材。")
    return hits, ""


def match_meal(
    meals: list[dict[str, Any]],
    *,
    meal_date: str = "",
    meal_type: str = "",
    dish_name: str = "",
) -> dict[str, Any] | None:
    # 删除/复刻必须唯一定位一餐；日期、餐次和菜名只是过滤器，不作为数据库主键。
    rows = list(meals)
    if meal_date:
        rows = [row for row in rows if str(row.get("meal_date") or "") == meal_date]
    if meal_type:
        rows = [row for row in rows if str(row.get("meal_type") or "") == meal_type]
    if dish_name:
        # 菜名匹配一餐内的 items，而不是把整餐标题当成单一菜品。
        named = [
            row
            for row in rows
            if any(dish_name in str(item.get("name") or "") for item in row.get("items") or [])
        ]
        if named:
            rows = named
    # 零条或多条都返回 None，由上游补充日期/餐次追问，绝不默认第一条。
    return rows[0] if len(rows) == 1 else None


def match_plan_item(
    plan: dict[str, Any] | None,
    *,
    meal_type: str = "",
    dish_name: str = "",
) -> dict[str, Any] | None:
    # 已保存方案可能跨多天，先扁平化所有餐项，再用餐次和菜名缩小范围。
    meals: list[dict[str, Any]] = []
    for day in (plan or {}).get("days") or []:
        meals.extend(day.get("meals") or [])
    rows = meals
    if meal_type:
        rows = [row for row in rows if str(row.get("meal_type") or "") == meal_type]
    if dish_name:
        named = [row for row in rows if dish_name in str(row.get("dish_name") or "")]
        if named:
            rows = named
    if len(rows) == 1:
        return rows[0]
    # 整个方案只有一餐时允许无过滤条件定位；多方案项时不猜测用户要换哪一个。
    if not meal_type and not dish_name and len(meals) == 1:
        return meals[0]
    return None


# 相对体重变化：胖了两斤 / 瘦了 1 公斤；1 斤按 0.5kg 换算，当前基础体重从实时档案读取。
_WEIGHT_GAIN = re.compile(
    r"(?:胖了|长胖了?|变胖了?|涨了|增重|增加了?|重了)\s*(\d+(?:\.\d+)?|[一二两三四五六七八九十半]+)\s*(公斤|kg|KG|千克|斤)?"
)
_WEIGHT_LOSS = re.compile(
    r"(?:瘦了|变瘦了?|轻了|减重|减少了?|掉了)\s*(\d+(?:\.\d+)?|[一二两三四五六七八九十半]+)\s*(公斤|kg|KG|千克|斤)?"
)
_CN_WEIGHT = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}


def relative_weight_kg(text: str) -> float | None:
    """从「胖了两斤/瘦了1公斤」取体重增量（kg，增为正减为负），未提及返回 None。"""
    blob = text or ""
    for pattern, sign in ((_WEIGHT_GAIN, 1.0), (_WEIGHT_LOSS, -1.0)):
        match = pattern.search(blob)
        if not match:
            continue
        raw, unit = match.group(1), match.group(2) or "斤"
        try:
            amount = float(raw)
        except ValueError:
            amount = _CN_WEIGHT.get(raw)
        if amount is None:
            continue
        # 中文口语默认斤；只有明确公斤/kg/千克才按 1:1 的 kg 折算。
        factor = 1.0 if unit in {"公斤", "kg", "KG", "千克"} else 0.5
        return sign * amount * factor
    return None


def _iso_date(text: str) -> str:
    # 仅抽取完整 ISO 日期，其它中文日期由 parse_day 显式处理。
    found = re.search(r"(\d{4}-\d{2}-\d{2})", text or "")
    return found.group(1) if found else ""


def parse_day(text: str, *, default: date | None = None) -> str:
    # 相对日期统一在服务端换算成账本使用的 YYYY-MM-DD，不让模型自行猜今天。
    today = date.today()
    if "前天" in text:
        return (today - timedelta(days=2)).isoformat()
    if "昨天" in text:
        return (today - timedelta(days=1)).isoformat()
    if "明天" in text:
        return (today + timedelta(days=1)).isoformat()
    iso = _iso_date(text)
    if iso:
        return iso
    if "今天" in text or "今日" in text:
        return today.isoformat()
    # 没提日期时可使用调用方默认值；无默认则保持未提供，不能暗中指定今天。
    return default.isoformat() if default else ""


def parse_meal_type(text: str) -> str:
    # 中文别名优先映射，英文枚举用于兼容模型或前端的直接输入。
    for label, value in _MEAL_CN.items():
        if label in (text or ""):
            return value
    lowered = (text or "").lower()
    for value in MEAL_EN:
        if value in lowered:
            return value
    return ""


def parse_expiry(text: str) -> str:
    # 到期日只接受明确的今天/明天或 ISO 日期，避免把普通数量数字解释成日期。
    if "明天" in text:
        return (date.today() + timedelta(days=1)).isoformat()
    if "今天" in text or "今日" in text:
        return date.today().isoformat()
    return _iso_date(text)


# 记餐食物名清洗：去掉“然后/大概/约/左右”等语气与连接词，避免把量词前的修饰语当食材。
_FOOD_FILLER_TOKENS = (
    "然后", "还有", "以及", "另外", "大概", "大约", "差不多", "左右", "一共", "总共",
    "共计", "总计", "约", "加上", "加", "吃了", "吃", "了", "的", "吧", "呢", "啊", "呀",
    "嘛", "就", "是", "有", "再", "再来", "其中", "里面", "配", "和", "与", "跟", "我",
    "今天", "今晚", "晚上", "中午", "早上", "早饭", "午饭", "晚饭", "早餐", "午餐", "晚餐",
)
_FOOD_FILLER_PATTERN = "|".join(sorted(_FOOD_FILLER_TOKENS, key=len, reverse=True))
_FOOD_LEAD_RE = re.compile(rf"^(?:{_FOOD_FILLER_PATTERN})+")
_FOOD_TAIL_RE = re.compile(rf"(?:{_FOOD_FILLER_PATTERN})+$")
# 量词前缀必须带单位，避免把“三文鱼”这类菜名开头的数字误删
_FOOD_QUANTITY_RE = re.compile(
    r"^[一二两三四五六七八九十半\d]+\s*(?:个|只|份|碗|杯|盘|盒|袋|瓶|片|块|根|串|颗|把|勺|斤|两)\s*"
)
_FOOD_NAME_MAX = 20


def clean_food_name(raw: object) -> str:
    """把规则或模型给出的菜名收干净；只剩修饰词/纯数字时返回空串表示不是食物。"""
    name = str(raw or "").strip(" ，,。.!！？?、;；:：")
    name = _FOOD_QUANTITY_RE.sub("", name)
    # 前后修饰词可能叠加（如“然后是大概”），循环剥离直到稳定
    for _ in range(4):
        cleaned = _FOOD_TAIL_RE.sub("", _FOOD_LEAD_RE.sub("", name))
        if cleaned == name:
            break
        name = cleaned
    name = name.strip(" ，,。.!！？?、;；:：")
    if not name or len(name) > _FOOD_NAME_MAX:
        return ""
    if re.fullmatch(r"[\d.\s]+", name) or name in _FOOD_FILLER_TOKENS:
        return ""
    return name


def _foods_from_text(text: str) -> list[dict[str, Any]]:
    # 带“克/g”的表达优先走精确克重路径，跳过后面的份数推测。
    foods = []
    matched = False
    for raw_name, weight in re.findall(
        r"([\u4e00-\u9fffA-Za-z0-9]{1,20}?)\s*(\d+(?:\.\d+)?)\s*(?:克|g|G)",
        text or "",
    ):
        matched = True
        cleaned = clean_food_name(raw_name)
        if not cleaned:
            continue
        foods.append({"name": cleaned, "weight_g": float(weight)})
    if matched and not foods:
        # 文本里有“xxx克”但紧挨数字的只剩“然后大概/约”等语气词：
        # 不把废话当食材，也不让非克重规则继续误拆，交给上层触发 LLM 补抽取。
        return []
    return foods


def _count_of(raw: str) -> int:
    # 没写份数默认一份；阿拉伯数字至少为 1，未认识的中文数词也安全回落一份。
    if not raw:
        return 1
    if raw.isdigit():
        return max(1, int(raw))
    return _COUNT_WORD.get(raw, 1)


def foods_from_meal_text(text: str) -> list[dict[str, Any]]:
    """从记餐多轮话里取出菜名和份数；克重留给后面按食材库份重补。"""
    weighted = _foods_from_text(text)
    if weighted:
        return weighted
    # 有明确克重但规则洗不出合法菜名（如「然后大概500g」），交给 LLM 结合上下文补抽取
    if re.search(r"\d+(?:\.\d+)?\s*(?:克|g|G)", text or ""):
        return []
    foods: list[dict[str, Any]] = []
    # 多轮文本逐行处理，最新同名菜会替换旧候选，确认与追问短句则直接忽略。
    for raw_line in (text or "").splitlines() or [text or ""]:
        line = raw_line.strip()
        if not line or _MEAL_SKIP.search(line) or _MEAL_NOT_LOG.search(line):
            continue
        if re.search(r"(不知道|不清楚).{0,8}(多少|克)", line):
            continue
        # 依次剥离记录动词、餐次和“吃了”，尽量留下用户真正报出的食物列表。
        line = re.sub(r"^(帮我)?(记录一下|记录)?", "", line)
        line = re.sub(r"^(早餐|午餐|晚餐|早饭|午饭|晚饭|加餐)", "", line)
        line = re.sub(r"^(吃了|吃的是|吃过)", "", line).strip(" ，,的")
        parsed: list[dict[str, Any]] = []
        # 顿号、逗号及“和/与”视为菜品分隔；没有用逗号拆烹饪步骤的语义，这里仅处理记餐列表。
        for part in re.split(r"[，,、和与]", line):
            piece = part.strip(" 。.!！")
            found = re.fullmatch(
                r"(?:(\d+)|([一两二三四五六七八九十]))?\s*(?:个|只|份|碗|杯)?\s*([\u4e00-\u9fff]{1,12})",
                piece,
            )
            if not found:
                continue
            name = clean_food_name(found.group(3))
            # 疑问词和不完整菜名不能进入记餐确认卡。
            if not name or name in {"早餐", "午餐", "晚餐", "克重", "什么", "包子馅"}:
                continue
            # 无克重时先保留 count，weight_g=0 是后续按份重补值的明确标记。
            parsed.append({"name": name, "count": _count_of(found.group(1) or found.group(2) or ""), "weight_g": 0})
        if len(parsed) == 1 and parsed[0]["name"].endswith("包"):
            # 更具体的“肉包/菜包”修正先前泛称“包子”，避免同一食品重复出现在确认卡。
            foods = [item for item in foods if not str(item.get("name") or "").endswith(("包", "包子")) and item.get("name") != "包子"]
        for item in parsed:
            # 同名食品采用后出现的信息，使用户续答能纠正上一轮份数。
            foods = [old for old in foods if old.get("name") != item["name"]]
            foods.append(item)
    return foods


def fill_meal_weights(foods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # 这里只生成确认卡预览克重，不写账本；用户可以在确认前修改模型或目录的预估值。
    filled = []
    for item in foods:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            weight = float(item.get("weight_g") or 0)
        except (TypeError, ValueError):
            weight = 0
        if weight <= 0:
            hit = find_ingredient(name)
            # shortcut: 库里没有的食物先按 100g 一份，确认卡上可改克重
            # 目录单份重量优先；未知食物 100g 是可编辑兜底，不应被当作精确营养测量。
            unit = float(hit.unit_weight_g) if hit is not None else 100.0
            # 份数缺失或非正数按一份，避免生成 0g 的无效记餐项。
            weight = unit * max(1, int(item.get("count") or 1))
        # 输出收敛为工具需要的 name/weight_g，内部 count 不直接传给记餐写工具。
        filled.append({"name": name, "weight_g": weight})
    return filled


def rule_extract(intent: str, text: str, forced_action: str = "") -> dict[str, Any]:
    # 先构造完整空模型，保证后续合并和调用方读取每个字段时都有稳定默认值。
    data = WriteExtract().model_dump()
    blob = text or ""
    # 专科 guarded 工具显式指定动作时以它为准，避免补答句里没有动词而无法抽取字段。
    action = forced_action or write_action(intent, blob)
    data["action"] = action
    if intent == "fridge_status":
        if action == "update_fridge_item":
            data["expiry_date"] = parse_expiry(blob)
            # 数量保留单位文本，真正生成参数时再由 fridge_quantity 规范化。
            qty = re.search(r"(\d+\s*(?:个|份|克|g|盒|袋|瓶))", blob)
            if qty:
                data["quantity"] = qty.group(1)
            for loc in LOCATIONS:
                if loc in blob:
                    data["location"] = loc
        elif action == "add_fridge_item":
            # 纯食材名整句就是名字；「加个X」才走动词后取词，避免依赖 LLM 补抽取。
            data["name"] = blob if is_bare_ingredient(blob) else fridge_add_name(blob)
            # 只有明确谈保质期/到期时才把相对日期当作到期日，减少无关日期的误抽取。
            data["expiry_date"] = parse_expiry(blob) if re.search(r"(保质期|到期|过期)", blob) else ""
            qty = re.search(r"(\d+\s*(?:个|份|克|g|盒|袋|瓶))", blob)
            if qty:
                data["quantity"] = qty.group(1)
    elif intent == "meals":
        data["meal_type"] = parse_meal_type(blob)
        data["meal_date"] = parse_day(blob)
        data["foods"] = foods_from_meal_text(blob)
        # 用户明确要记餐但没报餐次时使用午餐作为可编辑默认值，而不是阻塞整个流程。
        if action == "log_meal" and not data["meal_type"]:
            data["meal_type"] = "lunch"
    elif intent == "profile" and action:
        # 数值字段采用带字段名的正则，避免把其它数字误当身高、体重或年龄。
        weight = re.search(r"体重\D{0,8}(\d+(?:\.\d+)?)", blob)
        height = re.search(r"身高\D{0,8}(\d+(?:\.\d+)?)", blob)
        age = re.search(r"年龄\D{0,6}(\d{1,3})", blob)
        if weight:
            data["weight_kg"] = float(weight.group(1))
        if height:
            data["height_cm"] = float(height.group(1))
        if age:
            data["age"] = int(age.group(1))
        nick = re.search(r"昵称.{0,4}(?:改成|改为|换成)\s*([^\s，。]{1,20})", blob)
        if nick:
            data["nickname"] = nick.group(1)
        avoid_rm = re.search(r"忌口里的(.+?)去掉|去掉忌口(.+)", blob)
        if avoid_rm:
            # 删除列表支持常见分隔符，保留增量 remove 语义而不是覆盖整份档案。
            data["avoid_foods_remove"] = [x for x in re.split(r"[、,，和与]", avoid_rm.group(1) or avoid_rm.group(2) or "") if x]
        allergy = re.search(r"对(.+?)过敏|过敏原.{0,4}(?:加上|添加)\s*(.+)", blob)
        if allergy:
            token = (allergy.group(1) or allergy.group(2) or "").strip()
            if token:
                data["allergens_add"] = [token]
    elif intent == "meal_plan":
        if action == "apply_replace_plan_item":
            data["meal_type"] = parse_meal_type(blob)
        elif action == "preview_meal_plan":
            # 含“周”生成周方案，否则日方案；真正保存仍等待确认卡。
            data["plan_type"] = "week" if "周" in blob else "day"
    return data


def needs_llm(intent: str, extracted: dict[str, Any], text: str) -> bool:
    # 该守卫控制模型补抽取成本：规则结果足够时不额外调用 LLM。
    action = extracted.get("action") or ""
    # 无动作可能是复杂写句，需要模型区分查询与写入。
    if not action:
        return True
    # 更新至少要有到期日、数量、位置或名称之一，否则只能追问/补抽取，不能生成空更新。
    if action == "update_fridge_item" and not (
        extracted.get("expiry_date") or extracted.get("quantity") or extracted.get("location") or extracted.get("name")
    ):
        return True
    if action == "log_meal" and not extracted.get("foods"):
        return True
    # 档案空 patch 没有业务意义，任一标量或增量列表存在才可跳过补抽取。
    if action == "patch_profile" and not any(
        extracted.get(key) not in (None, "", []) for key in (*PROFILE_SCALARS, *PROFILE_LISTS)
    ):
        return True
    if intent == "fridge_status" and action in {"delete_fridge_item", "update_fridge_item"}:
        # 完全无中文对象线索时才要求模型补名；常规中文句保留规则结果，后续唯一匹配负责消歧。
        return not bool(re.search(r"[\u4e00-\u9fff]{1,20}", text or ""))
    return False


async def llm_extract(intent: str, text: str, catalog: str) -> dict[str, Any]:
    try:
        # catalog 是当前用户的真实对象摘要，供模型理解名称和日期；禁止它填写数据库 id。
        data = await ainvoke_structured(
            WriteExtract,
            "你只提取膳识家写入意图，不要执行写入，也不要编造用户没说的字段。"
            "action 只能是 add_fridge_item/update_fridge_item/delete_fridge_item/"
            "log_meal/clone_meal/delete_meal/patch_profile/preview_meal_plan/"
            "save_meal_plan/apply_replace_plan_item/save_weekly_report。"
            "meal_type 用 breakfast/lunch/dinner/snack。"
            "quantity 只填正整数。"
            f"category 只能是{'/'.join(INGREDIENT_CATEGORIES)}，按食材名推测。"
            "记餐时 foods 每项为 {name: 真实食物名, weight_g: 克重数字}，"
            "不要把「然后/大概/约/了」等语气词或数字当成食物名，没提到克重填 0。"
            "日期用 YYYY-MM-DD。删除冰箱时 state 只能是 expired 或 expiring，count 填用户说的件数。"
            "没说的字段留空。信息不够时把追问写进 ask。不要填写数据库 id。",
            f"今天：{date.today().isoformat()}\n意图：{intent}\n当前数据：{catalog}\n用户：{text}",
            feature="assistant_write",
            run_name="write.extract",
        )
        return data.model_dump()
    except Exception:  # noqa: BLE001
        # 空结果让上游继续使用规则字段或追问，模型故障不能绕过确认卡。
        return {}


def merge_extract(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    # base 是规则或已有结果，extra 只补缺；模型不得覆盖确定性解析出的数字、名称和动作。
    out = dict(base)
    for key, value in (extra or {}).items():
        # None、空串和空列表都视为缺失，其它值（包括 0）不会被误当成空缺。
        if out.get(key) in (None, "", []) and value not in (None, "", []):
            out[key] = value
    # 动作和追问也只在没有既有动作时补入，避免模型把已确定写动作改发成无关追问。
    if extra.get("action") and not base.get("action"):
        out["action"] = extra["action"]
    if extra.get("ask") and not out.get("action"):
        out["ask"] = extra["ask"]
    return out
