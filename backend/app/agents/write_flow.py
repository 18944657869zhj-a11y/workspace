"""写入固定节点：先查真实对象，再弹确认卡，确认后才落库。"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from app.agents.specialist import WRITE_TOOLS, _WRITE_LABELS
from app.domain.models import Category
from app.infra.cache import cache_delete, cache_get, cache_set
from app.llm.json import ainvoke_json
from app.modules.ingredient.repository import get_default_repo

_FRIDGE_DELETE = re.compile(r"(删除|删掉|删了|丢掉|去掉|移除|不要了|没删|没有删)")
_FRIDGE_UPDATE = re.compile(r"(改成|改为|改一下|更新|修改|没改)")
_ADD_VERBS = r"加一份|加一个|加个|加份|加点|加一点|添加|加上|放进去|放入|放进|加进去|加进"
_FRIDGE_ADD = re.compile(rf"({_ADD_VERBS}|没加|没有加)")
_FRIDGE_ADD_NAME = re.compile(rf"(?:{_ADD_VERBS})\s*([^\s，。！？、]{{1,20}})")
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
_MEAL_DELETE = re.compile(r"(删除|删掉|删了|去掉)")
_MEAL_LOG = re.compile(
    r"(记一餐|记午餐|记早餐|记晚餐|记下午餐|帮我记录|记录一下|记录这顿|记录早餐|记录午餐|记录晚餐|"
    r"(午餐|早餐|晚餐|加餐).{0,8}(克|g)|"
    r"(早餐|午餐|晚餐|早饭|午饭|晚饭|加餐).{0,6}吃了)"
)
_MEAL_NOT_LOG = re.compile(r"(没看到|没有记|没记上|没记录|没有记录|记录了呀|记录了吗|记录成功了吗)")
_MEAL_SKIP = re.compile(r"^(可以|好的|是的|确认|确定|行|不知道|不清楚)")
_COUNT_WORD = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_PROFILE_WRITE = re.compile(r"(改成|改为|修改|更新|改档案|加上|去掉|添加|删除|过敏|忌口|口味)")
_PLAN_WRITE = re.compile(r"(生成|保存|换一餐|换掉)")
_NUTRITION_WRITE = re.compile(r"保存.{0,8}(周报|营养周报)|(周报|营养周报).{0,6}保存")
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
_MEAL_EN = set(_MEAL_CN.values())
_LOCATIONS = ("冷藏", "冷冻", "常温")
_FRIDGE_CATEGORIES = ("谷薯", "蔬果", "肉蛋", "豆奶", "其他")
_DOUNAI_MARKS = ("奶", "豆腐", "豆浆", "黄豆", "豆干", "奶酪")
_ASK = {
    "fridge_status": "请告诉我要改哪一件冰箱食材，以及要添加、修改还是删除。",
    "meals": "请告诉我要记、复刻还是删除哪一餐；记餐时请带上每道菜的克重。",
    "profile": "请告诉我要改档案里的哪一项，以及改成什么。",
    "meal_plan": "请说明是生成方案、保存方案，还是替换某一餐。",
    "nutrition": "要保存营养周报的话，请直接说保存周报。",
}


class WriteExtract(BaseModel):
    action: str = ""
    name: str = ""
    quantity: str = ""
    location: str = ""
    category: str = ""
    expiry_date: str = ""
    meal_type: str = ""
    meal_date: str = ""
    foods: list[dict[str, Any]] = Field(default_factory=list)
    dish_name: str = ""
    nickname: str = ""
    gender: str = ""
    age: int | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    activity_level: str = ""
    goal: str = ""
    allergens_add: list[str] = Field(default_factory=list)
    allergens_remove: list[str] = Field(default_factory=list)
    avoid_foods_add: list[str] = Field(default_factory=list)
    avoid_foods_remove: list[str] = Field(default_factory=list)
    preferences_add: list[str] = Field(default_factory=list)
    preferences_remove: list[str] = Field(default_factory=list)
    plan_type: str = ""
    ask: str = ""


def write_action(intent: str, text: str) -> str:
    """查询返回空；写操作返回动作名。分流和抽取共用这一份判定。"""
    blob = text or ""
    if intent == "fridge_status":
        if _FRIDGE_DELETE.search(blob):
            return "delete_fridge_item"
        if _FRIDGE_UPDATE.search(blob):
            return "update_fridge_item"
        if _FRIDGE_ADD.search(blob):
            return "add_fridge_item"
        return ""
    if intent == "meals":
        if _MEAL_DELETE.search(blob):
            return "delete_meal"
        if "复刻" in blob:
            return "clone_meal"
        if _MEAL_LOG.search(blob) or _MEAL_NOT_LOG.search(blob):
            return "log_meal"
        return ""
    if intent == "profile":
        return "patch_profile" if _PROFILE_WRITE.search(blob) else ""
    if intent == "meal_plan":
        if not _PLAN_WRITE.search(blob):
            return ""
        if re.search(r"(换一餐|换掉)", blob):
            return "apply_replace_plan_item"
        if "保存" in blob and "生成" not in blob:
            return "save_meal_plan"
        return "preview_meal_plan"
    if intent == "nutrition":
        return "save_weekly_report" if _NUTRITION_WRITE.search(blob) else ""
    return ""


def is_write_turn(intent: str, text: str) -> bool:
    return bool(write_action(intent, text))


_QUERY_TURN = re.compile(r"(有什么|有哪些|有没有|怎么样|多少|临期|快坏了|吗\s*[？?]?$)")


def is_query_turn(text: str) -> bool:
    """本轮是在问情况，不能因为上一句要改数据就弹出确认卡。"""
    blob = (text or "").strip()
    if re.search(r"(不知道|不清楚|不记得).{0,8}(多少|克|重量|多重)", blob):
        return False
    return bool(blob) and bool(_QUERY_TURN.search(blob)) and not re.search(
        r"(加一份|加一个|加个|加份|加点|添加|加上|放进|加进|删除|删掉|删了|改成|改为|保存)",
        blob,
    )


_WRITE_FLOWS = frozenset({"fridge_status", "meals", "profile", "meal_plan", "nutrition"})
_WRITE_ACTIONS = frozenset(WRITE_TOOLS)


def decide_cache_key(user_id: int, text: str) -> str:
    return f"asst_write_decide:{int(user_id)}:{(text or '')[-240:]}"


def _classify_prompt() -> str:
    return (
            "只判断本轮这一句是否要求修改膳识家数据，不要参考更早的对话。"
            "只查询、询问有没有、看趋势或周报时 write=false，action 留空。"
        "用户要添加、删除、修改、记餐、复刻、生成或保存时 write=true。"
        "action 只能是 add_fridge_item/update_fridge_item/delete_fridge_item/"
        "log_meal/clone_meal/delete_meal/patch_profile/preview_meal_plan/"
        "save_meal_plan/apply_replace_plan_item/save_weekly_report。"
        "quantity 只填正整数。category 只能是谷薯/蔬果/肉蛋/豆奶/其他，按食材名推测。"
        "从上下文提取字段，没说的留空。不要执行写入。"
    )


class WriteDecision(WriteExtract):
    write: bool = False


async def classify_write(intent: str, text: str, user_id: int = 0, cache_text: str = "") -> dict[str, Any]:
    """关键词没命中时，用上下文判断要不要改数据。"""
    if intent not in _WRITE_FLOWS:
        return {"write": False, "action": ""}
    key = decide_cache_key(user_id, cache_text or text)
    cached = cache_get(key)
    if isinstance(cached, dict) and "write" in cached:
        return cached
    try:
        data = await ainvoke_json(
            _classify_prompt(),
            f"意图：{intent}\n用户：{text}",
            feature="assistant_write",
            schema=WriteDecision,
        )
    except Exception:  # noqa: BLE001
        data = {}
    action = str((data or {}).get("action") or "")
    write = bool((data or {}).get("write")) and action in _WRITE_ACTIONS
    decided = {**(data or {}), "write": write, "action": action if write else ""}
    cache_set(key, decided, ttl_sec=600)
    return decided


def cached_write_decision(user_id: int, text: str) -> dict[str, Any]:
    data = cache_get(decide_cache_key(user_id, text))
    return data if isinstance(data, dict) else {}


def fridge_quantity(raw: Any, default: str = "1") -> str:
    found = re.search(r"\d+", str(raw or ""))
    if not found:
        return default
    value = int(found.group(0))
    return str(value if value > 0 else 1)


def _clean_fridge_category(raw: str) -> str:
    text = (raw or "").strip()
    if text in ("蔬菜", "水果"):
        return "蔬果"
    return text if text in _FRIDGE_CATEGORIES else ""


def catalog_fridge_category(name: str) -> str:
    try:
        hit = get_default_repo().find_by_name(name)
    except Exception:  # noqa: BLE001
        return ""
    if hit is None:
        return ""
    if hit.category != Category.OTHER:
        return hit.category.label
    blob = " ".join([name, hit.name, *hit.aliases])
    return "豆奶" if any(mark in blob for mark in _DOUNAI_MARKS) else "其他"


async def infer_fridge_category(name: str, extracted: str = "") -> str:
    known = _clean_fridge_category(extracted)
    if known and known != "其他":
        return known
    catalog = catalog_fridge_category(name)
    if catalog:
        return catalog
    try:
        data = await ainvoke_json(
            "根据食材名称判断冰箱分类，只输出 category。category 只能是谷薯、蔬果、肉蛋、豆奶、其他。",
            f"食材：{name}",
            feature="assistant_write",
            schema=WriteExtract,
        )
        guessed = _clean_fridge_category(str((data or {}).get("category") or ""))
        if guessed:
            return guessed
    except Exception:  # noqa: BLE001
        pass
    return known or "其他"


def _clean_add_name(raw: str) -> str:
    name = re.sub(r"(到冰箱|进冰箱|里|吗|呢|吧|啊|呀)$", "", (raw or "").strip())
    name = name.strip(" 的")
    if not name or name in _GENERIC_ADD_NAMES or name.startswith(("什么", "啥", "哪")):
        return ""
    return name


def fridge_add_name(text: str) -> str:
    """从本轮添加句取食材名；跟进句没名字时，回看前文「有牛奶吗」。"""
    blob = (text or "").strip()
    if not blob:
        return ""
    last = blob.splitlines()[-1]
    named = _FRIDGE_ADD_NAME.search(last)
    name = _clean_add_name(named.group(1) if named else "")
    if name:
        return name
    asked = ""
    for match in re.finditer(r"(?:有没有|有)\s*([^\s，。！？]{1,12})", blob):
        token = _clean_add_name(match.group(1))
        if token:
            asked = token
    return asked


def write_cache_key(user_id: int, session_id: str) -> str:
    return f"asst_write_pending:{user_id}:{session_id or user_id}"


def write_draft_key(user_id: int, session_id: str) -> str:
    return f"asst_write_draft:{int(user_id)}:{session_id or user_id}"


def remember_write_draft(user_id: int, session_id: str, draft: dict[str, Any]) -> None:
    if isinstance(draft, dict) and draft.get("action"):
        cache_set(write_draft_key(user_id, session_id), draft, ttl_sec=3600)


def last_write_draft(user_id: int, session_id: str) -> dict[str, Any] | None:
    data = cache_get(write_draft_key(user_id, session_id))
    return data if isinstance(data, dict) and data.get("action") else None


def clear_write_draft(user_id: int, session_id: str) -> None:
    cache_delete(write_draft_key(user_id, session_id))


def last_plan_draft(user_id: int) -> dict[str, Any] | None:
    data = cache_get(f"asst_plan_draft:{user_id}")
    return data if isinstance(data, dict) and data.get("days") else None


def remember_plan_draft(user_id: int, draft: dict[str, Any]) -> None:
    if isinstance(draft, dict) and draft.get("days"):
        cache_set(f"asst_plan_draft:{user_id}", draft, ttl_sec=3600)


def match_fridge_item(items: list[dict[str, Any]], text: str, name: str = "") -> dict[str, Any] | None:
    rows = [row for row in items if row.get("name")]
    needle = (name or "").strip()
    if needle:
        exact = [row for row in rows if str(row["name"]) == needle]
        if len(exact) == 1:
            return exact[0]
        fuzzy = [row for row in rows if needle in str(row["name"]) or str(row["name"]) in needle]
        if len(fuzzy) == 1:
            return fuzzy[0]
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
    seq = re.search(r"第\s*(\d+)\s*[个件样]", text or "")
    if seq:
        index = int(seq.group(1))
        numbered = [{**row, "seq": i} for i, row in enumerate(rows, 1)]
        hit = next((row for row in numbered if row["seq"] == index), None)
        if hit:
            return hit
    return None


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


def _last_user_text(messages: list[Any]) -> str:
    for msg in reversed(messages or []):
        if isinstance(msg, HumanMessage):
            content = msg.content
            return content if isinstance(content, str) else str(content)
    return ""


def _recent_user_text(messages: list[Any], limit: int = 4) -> str:
    texts: list[str] = []
    for msg in messages or []:
        if isinstance(msg, HumanMessage):
            content = msg.content
            texts.append(content if isinstance(content, str) else str(content))
    return "\n".join(texts[-limit:])


def _parse_day(text: str, *, default: date | None = None) -> str:
    today = date.today()
    if "前天" in text:
        return (today - timedelta(days=2)).isoformat()
    if "昨天" in text:
        return (today - timedelta(days=1)).isoformat()
    if "明天" in text:
        return (today + timedelta(days=1)).isoformat()
    found = re.search(r"(\d{4}-\d{2}-\d{2})", text or "")
    if found:
        return found.group(1)
    if "今天" in text or "今日" in text:
        return today.isoformat()
    return default.isoformat() if default else ""


def _parse_meal_type(text: str) -> str:
    for label, value in _MEAL_CN.items():
        if label in (text or ""):
            return value
    lowered = (text or "").lower()
    for value in _MEAL_EN:
        if value in lowered:
            return value
    return ""


def _parse_expiry(text: str) -> str:
    if "明天" in text:
        return (date.today() + timedelta(days=1)).isoformat()
    if "今天" in text or "今日" in text:
        return date.today().isoformat()
    found = re.search(r"(\d{4}-\d{2}-\d{2})", text or "")
    return found.group(1) if found else ""


def _foods_from_text(text: str) -> list[dict[str, Any]]:
    foods = []
    for name, weight in re.findall(r"([\u4e00-\u9fffA-Za-z0-9]{1,20}?)\s*(\d+(?:\.\d+)?)\s*(?:克|g|G)", text or ""):
        cleaned = re.sub(r"^(记一餐|记午餐|记早餐|记晚餐|午餐|早餐|晚餐|加餐|吃了|记录)", "", name).strip(" ，,的")
        if cleaned:
            foods.append({"name": cleaned, "weight_g": float(weight)})
    return foods


def _count_of(raw: str) -> int:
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
    foods: list[dict[str, Any]] = []
    for raw_line in (text or "").splitlines() or [text or ""]:
        line = raw_line.strip()
        if not line or _MEAL_SKIP.search(line) or _MEAL_NOT_LOG.search(line):
            continue
        if re.search(r"(不知道|不清楚).{0,8}(多少|克)", line):
            continue
        line = re.sub(r"^(帮我)?(记录一下|记录)?", "", line)
        line = re.sub(r"^(早餐|午餐|晚餐|早饭|午饭|晚饭|加餐)", "", line)
        line = re.sub(r"^(吃了|吃的是|吃过)", "", line).strip(" ，,的")
        parsed: list[dict[str, Any]] = []
        for part in re.split(r"[，,、和与]", line):
            piece = part.strip(" 。.!！")
            found = re.fullmatch(
                r"(?:(\d+)|([一两二三四五六七八九十]))?\s*(?:个|只|份|碗|杯)?\s*([\u4e00-\u9fff]{1,12})",
                piece,
            )
            if not found:
                continue
            name = found.group(3)
            if name in {"早餐", "午餐", "晚餐", "克重", "什么", "包子馅"}:
                continue
            parsed.append({"name": name, "count": _count_of(found.group(1) or found.group(2) or ""), "weight_g": 0})
        if len(parsed) == 1 and parsed[0]["name"].endswith("包"):
            foods = [item for item in foods if not str(item.get("name") or "").endswith(("包", "包子")) and item.get("name") != "包子"]
        for item in parsed:
            foods = [old for old in foods if old.get("name") != item["name"]]
            foods.append(item)
    return foods


def fill_meal_weights(foods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    filled = []
    repo = get_default_repo()
    for item in foods:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        try:
            weight = float(item.get("weight_g") or 0)
        except (TypeError, ValueError):
            weight = 0
        if weight <= 0:
            hit = repo.find_by_name(name)
            # shortcut: 库里没有的食物先按 100g 一份，确认卡上可改克重
            unit = float(hit.unit_weight_g) if hit is not None else 100.0
            weight = unit * max(1, int(item.get("count") or 1))
        filled.append({"name": name, "weight_g": weight})
    return filled


def rule_extract(intent: str, text: str) -> dict[str, Any]:
    data = WriteExtract().model_dump()
    blob = text or ""
    action = write_action(intent, blob)
    data["action"] = action
    if intent == "fridge_status":
        if action == "update_fridge_item":
            data["expiry_date"] = _parse_expiry(blob)
            qty = re.search(r"(\d+\s*(?:个|份|克|g|盒|袋|瓶))", blob)
            if qty:
                data["quantity"] = qty.group(1)
            for loc in _LOCATIONS:
                if loc in blob:
                    data["location"] = loc
        elif action == "add_fridge_item":
            data["name"] = fridge_add_name(blob)
            data["expiry_date"] = _parse_expiry(blob) if re.search(r"(保质期|到期|过期)", blob) else ""
            qty = re.search(r"(\d+\s*(?:个|份|克|g|盒|袋|瓶))", blob)
            if qty:
                data["quantity"] = qty.group(1)
    elif intent == "meals":
        data["meal_type"] = _parse_meal_type(blob)
        data["meal_date"] = _parse_day(blob)
        data["foods"] = foods_from_meal_text(blob)
        if action == "log_meal" and not data["meal_type"]:
            data["meal_type"] = "lunch"
    elif intent == "profile" and action:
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
            data["avoid_foods_remove"] = [x for x in re.split(r"[、,，和与]", avoid_rm.group(1) or avoid_rm.group(2) or "") if x]
        allergy = re.search(r"对(.+?)过敏|过敏原.{0,4}(?:加上|添加)\s*(.+)", blob)
        if allergy:
            token = (allergy.group(1) or allergy.group(2) or "").strip()
            if token:
                data["allergens_add"] = [token]
    elif intent == "meal_plan":
        if action == "apply_replace_plan_item":
            data["meal_type"] = _parse_meal_type(blob)
        elif action == "preview_meal_plan":
            data["plan_type"] = "week" if "周" in blob else "day"
    return data


def _needs_llm(intent: str, extracted: dict[str, Any], text: str) -> bool:
    action = extracted.get("action") or ""
    if not action:
        return True
    if action == "update_fridge_item" and not (
        extracted.get("expiry_date") or extracted.get("quantity") or extracted.get("location") or extracted.get("name")
    ):
        return True
    if action == "log_meal" and not extracted.get("foods"):
        return True
    if action == "patch_profile" and not any(
        extracted.get(key) not in (None, "", [])
        for key in (
            "nickname",
            "gender",
            "age",
            "height_cm",
            "weight_kg",
            "activity_level",
            "goal",
            "allergens_add",
            "allergens_remove",
            "avoid_foods_add",
            "avoid_foods_remove",
            "preferences_add",
            "preferences_remove",
        )
    ):
        return True
    if intent == "fridge_status" and action in {"delete_fridge_item", "update_fridge_item"}:
        return not bool(re.search(r"[\u4e00-\u9fff]{1,20}", text or ""))
    return False


async def _llm_extract(intent: str, text: str, catalog: str) -> dict[str, Any]:
    try:
        data = await ainvoke_json(
            "你只提取膳识家写入意图，不要执行写入，也不要编造用户没说的字段。"
            "action 只能是 add_fridge_item/update_fridge_item/delete_fridge_item/"
            "log_meal/clone_meal/delete_meal/patch_profile/preview_meal_plan/"
            "save_meal_plan/apply_replace_plan_item/save_weekly_report。"
            "meal_type 用 breakfast/lunch/dinner/snack。"
            "quantity 只填正整数。category 只能是谷薯/蔬果/肉蛋/豆奶/其他，按食材名推测。"
            "日期用 YYYY-MM-DD。没说的字段留空。信息不够时把追问写进 ask。",
            f"今天：{date.today().isoformat()}\n意图：{intent}\n当前数据：{catalog}\n用户：{text}",
            feature="assistant_write",
            schema=WriteExtract,
        )
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _merge_extract(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in (extra or {}).items():
        if out.get(key) in (None, "", []) and value not in (None, "", []):
            out[key] = value
    if extra.get("action") and not base.get("action"):
        out["action"] = extra["action"]
    if extra.get("ask") and not out.get("action"):
        out["ask"] = extra["ask"]
    return out


async def _invoke(tool: BaseTool, args: dict[str, Any] | None = None) -> Any:
    raw = await tool.ainvoke(args or {})
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"raw": raw}
    return raw


def _tools(tools: list[BaseTool] | tuple[BaseTool, ...]) -> dict[str, BaseTool]:
    return {tool.name: tool for tool in tools}


def _ask(text: str) -> dict[str, Any]:
    return {"ask": text}


def _card(name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "args": args,
        "interrupt": {
            "action_requests": [
                {"name": name, "args": args, "description": _WRITE_LABELS.get(name, name)}
            ],
            "review_configs": [
                {"action_name": name, "allowed_decisions": ["approve", "edit", "reject"]}
            ],
        },
    }


def _profile_args(extracted: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {}
    for key in ("nickname", "gender", "age", "height_cm", "weight_kg", "activity_level", "goal"):
        if extracted.get(key) not in (None, ""):
            args[key] = extracted[key]
    for key in (
        "allergens_add",
        "allergens_remove",
        "avoid_foods_add",
        "avoid_foods_remove",
        "preferences_add",
        "preferences_remove",
    ):
        if extracted.get(key):
            args[key] = list(extracted[key])
    return args


async def prepare_write(
    *,
    intent: str,
    text: str,
    tools: list[BaseTool],
    user_id: int,
    cache_text: str = "",
) -> dict[str, Any]:
    named = _tools(tools)
    extracted = rule_extract(intent, text)
    current = cache_text or text
    if not extracted.get("action") and not is_query_turn(current):
        extracted = _merge_extract(extracted, cached_write_decision(user_id, current))
    catalog = ""
    fridge_items: list[dict[str, Any]] = []
    meals: list[dict[str, Any]] = []
    plan: dict[str, Any] | None = None
    if intent == "fridge_status" and "fridge_list" in named:
        fridge_items = list((await _invoke(named["fridge_list"])).get("items") or [])
        catalog = json.dumps(
            [{"id": row.get("id"), "name": row.get("name"), "seq": row.get("seq")} for row in fridge_items],
            ensure_ascii=False,
        )
    elif intent == "meals" and "meals_history" in named:
        meals = list((await _invoke(named["meals_history"], {"days": 7})).get("meals") or [])
        catalog = json.dumps(
            [
                {
                    "meal_id": row.get("meal_id"),
                    "meal_date": row.get("meal_date"),
                    "meal_type": row.get("meal_type"),
                    "items": [item.get("name") for item in row.get("items") or []],
                }
                for row in meals
            ],
            ensure_ascii=False,
        )
    elif intent == "meal_plan" and "latest_meal_plan" in named:
        plan = (await _invoke(named["latest_meal_plan"])).get("plan")
        catalog = json.dumps(plan or {}, ensure_ascii=False)
    elif intent == "profile" and "get_profile" in named:
        catalog = json.dumps(await _invoke(named["get_profile"]), ensure_ascii=False)
    if _needs_llm(intent, extracted, text):
        extracted = _merge_extract(extracted, await _llm_extract(intent, text, catalog))
    action = str(extracted.get("action") or "")
    if extracted.get("ask") and not action:
        return _ask(str(extracted["ask"]))

    if action == "add_fridge_item":
        name = _clean_add_name(str(extracted.get("name") or "")) or fridge_add_name(text)
        if not name:
            return _ask("请告诉我要添加的食材名称。")
        args = {
            "name": name,
            "quantity": fridge_quantity(extracted.get("quantity")),
            "location": extracted.get("location") if extracted.get("location") in _LOCATIONS else "冷藏",
            "category": await infer_fridge_category(name, str(extracted.get("category") or "")),
        }
        if extracted.get("expiry_date"):
            args["expiry_date"] = extracted["expiry_date"]
        return _card("add_fridge_item", args)

    if action in {"update_fridge_item", "delete_fridge_item"}:
        current = match_fridge_item(fridge_items, text, str(extracted.get("name") or ""))
        if current is None:
            extracted = _merge_extract(extracted, await _llm_extract(intent, text, catalog))
            current = match_fridge_item(fridge_items, text, str(extracted.get("name") or ""))
        if current is None:
            return _ask("没有找到对应食材，请告诉我冰箱里的具体名称。")
        if action == "delete_fridge_item":
            return _card("delete_fridge_item", {"item_id": int(current["id"])})
        args = {"item_id": int(current["id"])}
        if extracted.get("name") and extracted["name"] != current["name"]:
            args["name"] = extracted["name"]
        if extracted.get("quantity"):
            args["quantity"] = fridge_quantity(extracted["quantity"])
        if extracted.get("location") in _LOCATIONS:
            args["location"] = extracted["location"]
        if extracted.get("category"):
            args["category"] = await infer_fridge_category(
                str(extracted.get("name") or current.get("name") or ""),
                str(extracted.get("category") or ""),
            )
        expiry = extracted.get("expiry_date") or _parse_expiry(text)
        if expiry:
            args["expiry_date"] = expiry
        if len(args) == 1:
            return _ask("请告诉我要改这件食材的数量、位置还是到期日。")
        return _card("update_fridge_item", args)

    if action == "log_meal":
        foods = []
        for item in extracted.get("foods") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            try:
                weight = float(item.get("weight_g") or 0)
            except (TypeError, ValueError):
                weight = 0
            if name:
                foods.append({"name": name, "weight_g": weight, "count": item.get("count") or 1})
        foods = fill_meal_weights(foods or foods_from_meal_text(text))
        if not foods:
            asked = _ask("请告诉我这餐吃了什么。克重不知道也可以，确认卡上会按常见份量先填。")
            asked["draft"] = {
                "action": "log_meal",
                "meal_type": extracted.get("meal_type") if extracted.get("meal_type") in _MEAL_EN else "",
                "foods": [],
            }
            return asked
        meal_type = extracted.get("meal_type") if extracted.get("meal_type") in _MEAL_EN else "lunch"
        return _card("log_meal", {"foods": foods, "meal_type": meal_type})

    if action in {"clone_meal", "delete_meal"}:
        meal = match_meal(
            meals,
            meal_date=str(extracted.get("meal_date") or _parse_day(text)),
            meal_type=str(extracted.get("meal_type") or _parse_meal_type(text)),
            dish_name=str(extracted.get("dish_name") or ""),
        )
        if meal is None:
            meal = match_meal(meals, dish_name=str(extracted.get("dish_name") or ""))
        if meal is None:
            extracted = _merge_extract(extracted, await _llm_extract(intent, text, catalog))
            meal = match_meal(
                meals,
                meal_date=str(extracted.get("meal_date") or _parse_day(text)),
                meal_type=str(extracted.get("meal_type") or _parse_meal_type(text)),
                dish_name=str(extracted.get("dish_name") or ""),
            )
        if meal is None:
            return _ask("没有找到对应餐次，请说明是哪一天的哪一餐。")
        args = {"meal_id": int(meal["meal_id"])}
        if action == "clone_meal":
            target = extracted.get("meal_type") if extracted.get("meal_type") in _MEAL_EN else meal.get("meal_type")
            args["meal_type"] = target
        return _card(action, args)

    if action == "patch_profile":
        args = _profile_args(extracted)
        if not args:
            return _ask("请告诉我要改档案里的哪一项，以及改成什么。")
        return _card("patch_profile", args)

    if action == "save_weekly_report":
        return _card("save_weekly_report", {})

    if action in {"preview_meal_plan", "save_meal_plan"}:
        draft = last_plan_draft(user_id) if action == "save_meal_plan" else None
        if not (isinstance(draft, dict) and draft.get("days")):
            plan_type = extracted.get("plan_type") if extracted.get("plan_type") in {"day", "week"} else (
                "week" if "周" in text else "day"
            )
            preview = named.get("preview_meal_plan")
            if preview is None:
                return _ask("现在没法生成膳食方案，请稍后再试。")
            draft = await _invoke(preview, {"plan_type": plan_type, "use_fridge": True})
            if isinstance(draft, dict):
                remember_plan_draft(user_id, draft)
        if not (isinstance(draft, dict) and draft.get("days")):
            return _ask("方案草稿不完整，请重新生成一次。")
        return _card("save_meal_plan", {"draft": draft})

    if action == "apply_replace_plan_item":
        item = match_plan_item(
            plan,
            meal_type=str(extracted.get("meal_type") or _parse_meal_type(text)),
            dish_name=str(extracted.get("dish_name") or ""),
        )
        if item is None or not item.get("id"):
            return _ask("没有找到要替换的那一餐。请先保存方案，并说明要换早餐、午餐还是晚餐。")
        preview = named.get("preview_replace_plan_item")
        if preview is None:
            return _ask("现在没法预览换餐，请稍后再试。")
        draft = await _invoke(preview, {"item_id": int(item["id"]), "reason": text[:80] or "换个口味"})
        if not (isinstance(draft, dict) and draft.get("dish_name")):
            return _ask("替换草稿不完整，请再说一次要换哪一餐。")
        return _card("apply_replace_plan_item", {"item_id": int(item["id"]), "draft": draft})

    return _ask(extracted.get("ask") or _ASK.get(intent, "请再说一次要改的内容。"))


def _decision(resume: Any) -> dict[str, Any]:
    if isinstance(resume, dict):
        rows = resume.get("decisions") or []
        if rows and isinstance(rows[0], dict):
            return rows[0]
        if resume.get("type"):
            return resume
    if isinstance(resume, list) and resume and isinstance(resume[0], dict):
        return resume[0]
    return {"type": "reject"}


def _success_text(name: str, args: dict[str, Any], result: Any) -> str:
    data = result if isinstance(result, dict) else {}
    if name == "delete_fridge_item":
        return "已按确认从冰箱移除这件食材。" if data.get("success", True) else "这件食材没有删掉。"
    if name == "add_fridge_item":
        return f"已按确认把{args.get('name') or '食材'}加入冰箱。"
    if name == "update_fridge_item":
        return "已按确认更新这件冰箱食材。" if data.get("success", True) else "这件食材没有更新成功。"
    if name == "log_meal":
        return "已按确认记下这餐。" if data.get("meal_id") else str(data.get("message") or "这餐没有记上。")
    if name == "clone_meal":
        return "已按确认复刻这餐。" if data.get("meal_id") else "这餐没有复刻成功。"
    if name == "delete_meal":
        return "已按确认删除这餐。" if data.get("success", True) else "这餐没有删掉。"
    if name == "patch_profile":
        return "已按确认更新健康档案。"
    if name == "save_meal_plan":
        return "已按确认保存膳食方案。"
    if name == "apply_replace_plan_item":
        return "已按确认替换方案中的这一餐。"
    if name == "save_weekly_report":
        return "已按确认保存营养周报。"
    return "已按确认完成这项修改。"


def _tool_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "save_weekly_report":
        return {}
    if name == "delete_fridge_item":
        return {"item_id": int(args["item_id"])}
    if name == "delete_meal":
        return {"meal_id": int(args["meal_id"])}
    if name == "clone_meal":
        out = {"meal_id": int(args["meal_id"])}
        if args.get("meal_type"):
            out["meal_type"] = args["meal_type"]
        return out
    if name == "save_meal_plan":
        draft = args.get("draft")
        if isinstance(draft, str):
            draft = json.loads(draft)
        return {"draft": draft}
    if name == "apply_replace_plan_item":
        draft = args.get("draft")
        if isinstance(draft, str):
            draft = json.loads(draft)
        return {"item_id": int(args["item_id"]), "draft": draft}
    return dict(args)


async def run_write(state: dict[str, Any], tools: list[BaseTool]) -> dict[str, Any]:
    user_id = int(state.get("user_id") or 0)
    session_id = str(state.get("session_id") or "")
    intent = str(state.get("intent") or state.get("active_workflow") or "")
    messages = list(state.get("messages") or [])
    current = _last_user_text(messages)
    # 本轮已带食材名时只用本轮，避免上一句「添加食材吗」污染抽取；跟进句缺名字再看近几轮。
    recent = _recent_user_text(messages) or current
    follow_up = bool(re.search(r"(这个|那个|它|刚才)", current)) and not fridge_add_name(current)
    meal_follow = intent == "meals" and (
        bool(last_write_draft(user_id, session_id)) or bool(_MEAL_NOT_LOG.search(current))
    )
    if follow_up or meal_follow or (
        write_action(intent, current) == "add_fridge_item" and not fridge_add_name(current)
    ):
        text = recent
    else:
        text = current or recent
    key = write_cache_key(user_id, session_id)
    prepared = cache_get(key)
    if not (isinstance(prepared, dict) and prepared.get("user_text") == current and prepared.get("name") in WRITE_TOOLS):
        prepared = await prepare_write(
            intent=intent, text=text, tools=tools, user_id=user_id, cache_text=current
        )
        if prepared.get("ask"):
            remember_write_draft(user_id, session_id, prepared.get("draft") or {"action": "log_meal"})
            return {
                "messages": [AIMessage(content=str(prepared["ask"]))],
                "write_handled": True,
            }
        clear_write_draft(user_id, session_id)
        prepared = {**prepared, "user_text": current}
        # interrupt 续跑会重进本节点；缓存确认卡参数，避免方案预览被重新生成。
        cache_set(key, prepared, ttl_sec=3600)
    resume = interrupt(prepared["interrupt"])
    cache_delete(key)
    decision = _decision(resume)
    name = str(prepared["name"])
    if decision.get("type") == "reject":
        return {
            "messages": [AIMessage(content="已取消这项修改。")],
            "write_handled": True,
        }
    args = prepared.get("args") or {}
    if decision.get("type") == "edit":
        edited = (decision.get("edited_action") or {}).get("args")
        if isinstance(edited, dict):
            args = edited
    tool = _tools(tools).get(name)
    if tool is None:
        return {
            "messages": [AIMessage(content="这项修改暂时无法执行。")],
            "write_handled": True,
        }
    try:
        result = await _invoke(tool, _tool_args(name, args))
    except Exception:  # noqa: BLE001
        return {
            "messages": [AIMessage(content="这项修改没有写进去，请稍后再试。")],
            "write_handled": True,
        }
    answer = _success_text(name, args, result)
    return {
        "messages": [
            ToolMessage(content=json.dumps(result, ensure_ascii=False, default=str), name=name, tool_call_id="write"),
            AIMessage(content=answer),
        ],
        "write_handled": True,
    }
