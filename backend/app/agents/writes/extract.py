"""写准备对账与字段清洗：按槽位名称对上真实对象，不从原话抽意图。"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from app.agents.writes.policy import WriteExtract
from app.domain.fridge import DEFAULT_CATEGORY, INGREDIENT_CATEGORIES, LOCATIONS, normalize_fridge_category
from app.domain.ingredient_catalog import find_ingredient
from app.domain.models import Category
from app.llm.json import ainvoke_structured

# 泛称、指代和疑问词不是可保存的食材名。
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
MEAL_EN = {"breakfast", "lunch", "dinner", "snack"}
_DOUNAI_MARKS = ("奶", "豆腐", "豆浆", "黄豆", "豆干", "奶酪")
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
    return str(value if value > 0 else 1)


def _clean_fridge_category(raw: str) -> str:
    text = (raw or "").strip()
    if text in ("蔬菜", "水果"):
        return "蔬果"
    return text if text in INGREDIENT_CATEGORIES else ""


def catalog_fridge_category(name: str) -> str:
    try:
        hit = find_ingredient(name)
    except Exception:  # noqa: BLE001
        return ""
    if hit is None:
        return ""
    if hit.category != Category.OTHER:
        return hit.category.label
    blob = " ".join([name, hit.name, *hit.aliases])
    return "豆奶" if any(mark in blob for mark in _DOUNAI_MARKS) else DEFAULT_CATEGORY


async def infer_fridge_category(name: str, extracted: str = "") -> str:
    known = _clean_fridge_category(extracted)
    if known and known != DEFAULT_CATEGORY:
        return known
    catalog = catalog_fridge_category(name)
    if catalog:
        return catalog
    try:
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
    return known or normalize_fridge_category(extracted)


def clean_add_name(raw: str) -> str:
    name = re.sub(r"(到冰箱|进冰箱|里|吗|呢|吧|啊|呀)$", "", (raw or "").strip())
    name = name.strip(" 的")
    if not name or name in _GENERIC_ADD_NAMES or name.startswith(("什么", "啥", "哪")):
        return ""
    return name


def match_fridge_item(items: list[dict[str, Any]], name: str = "") -> dict[str, Any] | None:
    # 只用槽位名称对实时库存；对不上就返回空，由上游追问。
    rows = [row for row in items if row.get("name")]
    needle = (name or "").strip()
    if not needle:
        return None
    exact = [row for row in rows if str(row["name"]) == needle]
    if len(exact) == 1:
        return exact[0]
    fuzzy = [row for row in rows if needle in str(row["name"]) or str(row["name"]) in needle]
    if len(fuzzy) == 1:
        return fuzzy[0]
    return None


def _fridge_state_items(items: list[dict[str, Any]], state: str) -> list[dict[str, Any]]:
    if state == "expired":
        return [row for row in items if row.get("state") == "expired"]
    if state == "expiring":
        return [row for row in items if row.get("state") in {"expiring", "soon"}]
    return []


def fridge_delete_ask(items: list[dict[str, Any]], reason: str) -> str:
    rows = [row for row in items if row.get("state") in {"expired", "expiring", "soon"}]
    if not rows:
        return f"{reason}当前没有已过期或临期的食材。"
    labels = []
    for row in rows:
        mark = "已过期" if row.get("state") == "expired" else "临期"
        labels.append(f"{row.get('name')}（{mark}）")
    return f"{reason}当前这些需要确认：{'、'.join(labels)}。"


def match_meal(
    meals: list[dict[str, Any]],
    *,
    meal_date: str = "",
    meal_type: str = "",
    dish_name: str = "",
) -> dict[str, Any] | None:
    rows = list(meals)
    if meal_date:
        rows = [row for row in rows if str(row.get("meal_date") or "") == meal_date]
    if meal_type:
        rows = [row for row in rows if str(row.get("meal_type") or "") == meal_type]
    if dish_name:
        named = [
            row
            for row in rows
            if any(dish_name in str(item.get("name") or "") for item in row.get("items") or [])
        ]
        if named:
            rows = named
    return rows[0] if len(rows) == 1 else None


def match_plan_item(
    plan: dict[str, Any] | None,
    *,
    meal_type: str = "",
    dish_name: str = "",
) -> dict[str, Any] | None:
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
    if not meal_type and not dish_name and len(meals) == 1:
        return meals[0]
    return None


# 相对体重变化：胖了两斤 / 瘦了 1 公斤；模型没给绝对公斤数时才用实时档案换算。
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
        factor = 1.0 if unit in {"公斤", "kg", "KG", "千克"} else 0.5
        return sign * amount * factor
    return None


def _iso_date(text: str) -> str:
    found = re.search(r"(\d{4}-\d{2}-\d{2})", text or "")
    return found.group(1) if found else ""


def parse_expiry(text: str) -> str:
    # 到期日只接受明确的今天/明天或 ISO 日期。
    if "明天" in text:
        return (date.today() + timedelta(days=1)).isoformat()
    if "今天" in text or "今日" in text:
        return date.today().isoformat()
    return _iso_date(text)


_FOOD_FILLER_TOKENS = (
    "然后", "还有", "以及", "另外", "大概", "大约", "差不多", "左右", "一共", "总共",
    "共计", "总计", "约", "加上", "加", "吃了", "吃", "了", "的", "吧", "呢", "啊", "呀",
    "嘛", "就", "是", "有", "再", "再来", "其中", "里面", "配", "和", "与", "跟", "我",
    "今天", "今晚", "晚上", "中午", "早上", "早饭", "午饭", "晚饭", "早餐", "午餐", "晚餐",
)
_FOOD_FILLER_PATTERN = "|".join(sorted(_FOOD_FILLER_TOKENS, key=len, reverse=True))
_FOOD_LEAD_RE = re.compile(rf"^(?:{_FOOD_FILLER_PATTERN})+")
_FOOD_TAIL_RE = re.compile(rf"(?:{_FOOD_FILLER_PATTERN})+$")
_FOOD_QUANTITY_RE = re.compile(
    r"^[一二两三四五六七八九十半\d]+\s*(?:个|只|份|碗|杯|盘|盒|袋|瓶|片|块|根|串|颗|把|勺|斤|两)\s*"
)
_FOOD_NAME_MAX = 20


def clean_food_name(raw: object) -> str:
    """把模型给出的菜名收干净；只剩修饰词/纯数字时返回空串表示不是食物。"""
    name = str(raw or "").strip(" ，,。.!！？?、;；:：")
    name = _FOOD_QUANTITY_RE.sub("", name)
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


def fill_meal_weights(foods: list[dict[str, Any]]) -> list[dict[str, Any]]:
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
            unit = float(hit.unit_weight_g) if hit is not None else 100.0
            weight = unit * max(1, int(item.get("count") or 1))
        filled.append({"name": name, "weight_g": weight})
    return filled
