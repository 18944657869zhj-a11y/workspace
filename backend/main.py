"""膳识家复刻后端入口：CORS + 核心接口（识别 / 记餐 / 今日汇总）。

统一响应包裹：{code, message, data}；code=0 成功。
"""

from __future__ import annotations

import itertools
from datetime import date
from typing import Any

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.workflows.recognize_flow import recognize_image  # ponytail: 绝对导入，勿改为相对（uvicorn main:app 顶层运行）

app = FastAPI(title="膳识家复刻后端")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # ponytail: 学习项目全放开，部署时收紧为前端域名
    allow_methods=["*"],
    allow_headers=["*"],
)

# ponytail: 内存存储跑通闭环，接 MySQL 后替换为落库
_meals: list[dict[str, Any]] = []
_IDS = itertools.count(1)


def ok(data: Any = None) -> dict[str, Any]:
    return {"code": 0, "message": "ok", "data": data}


def err(code: int, message: str) -> dict[str, Any]:
    return {"code": code, "message": message, "data": None}


# ---------- 识别 ----------
@app.post("/api/recognize/food")
async def recognize_food(
    image: UploadFile = File(...),
    meal_type: str = Form("lunch"),
    people_count: int = Form(1),
) -> dict[str, Any]:
    data = await image.read()
    try:
        result = recognize_image(data, meal_type=meal_type, people_count=people_count)
    except RuntimeError as exc:
        return err(50001, str(exc))
    except Exception as exc:  # noqa: BLE001
        return err(50000, f"识别异常：{exc}")
    return ok(result.model_dump(mode="json"))


# ---------- 记餐 ----------
class MealItem(BaseModel):
    name: str
    category: str | None = None
    weight_g: float = 0
    calories: float = 0
    protein_g: float = 0
    fat_g: float = 0
    carbs_g: float = 0
    fiber_g: float = 0


class MealCreate(BaseModel):
    meal_date: str = Field(default_factory=lambda: date.today().isoformat())
    meal_type: str = "lunch"
    source: str = "recognition"
    items: list[MealItem] = []


@app.post("/api/meals")
async def create_meal(payload: MealCreate) -> dict[str, Any]:
    meal = payload.model_dump()
    meal["meal_id"] = next(_IDS)
    _meals.append(meal)
    return ok({"meal_id": meal["meal_id"]})


@app.get("/api/meals/today")
async def meals_today() -> dict[str, Any]:
    today = date.today().isoformat()
    meals = [m for m in _meals if m["meal_date"] == today]
    return ok({"meals": meals})


@app.delete("/api/meals/{meal_id}")
async def delete_meal(meal_id: int) -> dict[str, Any]:
    global _meals
    before = len(_meals)
    _meals = [m for m in _meals if m["meal_id"] != meal_id]
    return ok({"success": len(_meals) < before})


# ---------- 今日营养汇总 ----------
@app.get("/api/nutrition/summary")
async def nutrition_summary() -> dict[str, Any]:
    today = date.today().isoformat()
    items = [it for m in _meals if m["meal_date"] == today for it in m["items"]]

    actual = {
        "calories": sum(it["calories"] for it in items),
        "protein_g": sum(it["protein_g"] for it in items),
        "fat_g": sum(it["fat_g"] for it in items),
        "carbs_g": sum(it["carbs_g"] for it in items),
        "fiber_g": sum(it["fiber_g"] for it in items),
    }
    target = {"calories": 2000, "protein_g": 60, "fat_g": 50, "carbs_g": 280, "fiber_g": 25}
    achievement = {k: round(actual[k] / target[k] * 100) for k in target}

    cats = {it["category"] for it in items if it.get("category")}
    variety = {"current": len(cats), "target": 12, "percent": round(len(cats) / 12 * 100)}

    return ok({
        "date": today,
        "actual": actual,
        "target": target,
        "achievement": achievement,
        "balance_score": round(min(10, sum(achievement.values()) / 500 * 10), 1),
        "happiness_index": round(min(10, 5 + len(items) * 0.5), 1),
        "ingredient_variety": variety,
    })


# ==================== 顶部 5 个 AI 功能 ====================
# 依据《中国居民膳食指南(2022)》约束生成；所有 LLM 接口失败时降级 mock，保证演示不中断。

from app.services.llm_client import LLMClient  # noqa: E402

_llm = LLMClient()

_GUIDE = "依据《中国居民膳食指南（2022）》：每日 12 种以上食材，谷薯/蔬果/肉蛋/奶豆均衡，控油控盐控糖。"


def _mock_recipes(meal_type: str) -> dict:
    return {"recipes": [
        {"name": "番茄炒蛋", "calories": 240, "time_min": 15, "difficulty": "简单",
         "ingredients": [{"name": "番茄", "amount": "2个"}, {"name": "鸡蛋", "amount": "3个"}],
         "steps": ["番茄切块，鸡蛋打散加少许盐", "热油先炒蛋盛出", "下番茄炒出汁，回锅合炒", "调味出锅"]},
        {"name": "蒜蓉西兰花", "calories": 90, "time_min": 10, "difficulty": "简单",
         "ingredients": [{"name": "西兰花", "amount": "半颗"}, {"name": "大蒜", "amount": "3瓣"}],
         "steps": ["西兰花焯水 1 分钟", "蒜蓉爆香", "下西兰花大火快炒", "加盐出锅"]},
    ], "tip": "这一餐搭配了优质蛋白和蔬菜，记得再补一份主食哦。", "source": "mock"}


# ---------- ① 冰箱管家 ----------
_fridge: list[dict[str, Any]] = []
_fridge_ids = itertools.count(1)


class FridgeItemIn(BaseModel):
    name: str
    quantity: str = "1 份"
    location: str = "冷藏"      # 冷藏 / 冷冻 / 常温
    expiry_date: str           # YYYY-MM-DD
    category: str = "其他"


def _expiry(expiry_date: str) -> dict[str, Any]:
    days = (date.fromisoformat(expiry_date) - date.today()).days
    state = "expired" if days < 0 else "expiring" if days <= 2 else "soon" if days <= 5 else "fresh"
    return {"days_left": days, "state": state}


@app.get("/api/fridge/ingredients")
async def fridge_list() -> dict[str, Any]:
    items = [{**it, **_expiry(it["expiry_date"])} for it in _fridge]
    items.sort(key=lambda x: x["days_left"])
    counts = {s: sum(1 for i in items if i["state"] == s) for s in ("expired", "expiring", "soon", "fresh")}
    return ok({"items": items, "counts": counts})


@app.post("/api/fridge/ingredients")
async def fridge_add(payload: FridgeItemIn) -> dict[str, Any]:
    item = payload.model_dump()
    item["id"] = next(_fridge_ids)
    item["added_at"] = date.today().isoformat()
    _fridge.append(item)
    return ok(item)


@app.delete("/api/fridge/ingredients/{item_id}")
async def fridge_delete(item_id: int) -> dict[str, Any]:
    global _fridge
    before = len(_fridge)
    _fridge = [i for i in _fridge if i["id"] != item_id]
    return ok({"success": len(_fridge) < before})


@app.post("/api/fridge/clear-stock-recipes")
async def fridge_clear_stock() -> dict[str, Any]:
    """基于临期食材生成清库存菜谱。"""
    items = sorted(_fridge, key=lambda x: x["days_left"] if (d := _expiry(x["expiry_date"])) else 0)
    urgent = [i["name"] for i in _fridge if _expiry(i["expiry_date"])["state"] in ("expired", "expiring", "soon")]
    if not urgent:
        return ok({"recipes": [], "tip": "冰箱里暂时没有临期食材，继续保持！", "source": "empty"})
    try:
        data = _llm.chat_json(
            "你是营养师和厨师。" + _GUIDE
            + "根据用户冰箱里快过期的食材生成 2 道清库存菜谱。只输出 JSON："
            + '{"recipes": [{"name": "...", "calories": 0, "time_min": 0, "difficulty": "...", '
            + '"ingredients": [{"name": "...", "amount": "..."}], "steps": ["..."]}], '
            + '"tip": "一句清库存建议"}',
            f"快过期的食材（优先消耗）：{('、'.join(urgent))}。冰箱里还有：{('、'.join(i['name'] for i in items))}。",
        )
        return ok({**data, "urgent": urgent, "source": "llm"})
    except Exception as exc:  # noqa: BLE001
        mock = _mock_recipes("dinner")
        mock["tip"] = f"AI 暂不可用（{exc}），这是示例菜谱；请优先消耗：{'、'.join(urgent)}"
        return ok({**mock, "urgent": urgent})


# ---------- ② 吃什么呢 ----------
@app.post("/api/what-to-eat/recipes")
async def what_to_eat(meal_type: str = Form("lunch"), people_count: int = Form(1)) -> dict[str, Any]:
    """按餐次/人数生成菜谱，有库存则结合冰箱食材。"""
    stock = "、".join(i["name"] for i in _fridge) or "（冰箱空）"
    try:
        data = _llm.chat_json(
            "你是营养师和厨师。" + _GUIDE
            + f"为用户{meal_type}生成 2-3 道菜谱（人数 {people_count}），优先使用冰箱现有食材。只输出 JSON："
            + '{"recipes": [{"name": "...", "calories": 0, "time_min": 0, "difficulty": "...", '
            + '"ingredients": [{"name": "...", "amount": "..."}], "steps": ["..."]}], "tip": "一句营养建议"}',
            f"餐次：{meal_type}，人数：{people_count}。冰箱现有食材：{stock}。",
        )
        return ok(data)
    except Exception:  # noqa: BLE001
        return ok(_mock_recipes(meal_type))


@app.post("/api/what-to-eat/order-check")
async def order_check(image: UploadFile = File(...)) -> dict[str, Any]:
    """拍菜单 → 评估菜品、推荐搭配。"""
    data = await image.read()
    try:
        result = _llm.chat_json(
            "你是点餐营养顾问。" + _GUIDE
            + "用户上传了菜单照片，评估菜品健康度并给出搭配建议。只输出 JSON："
            + '{"dishes": [{"name": "...", "recommend": true, "reason": "..."}], "pairing": "推荐搭配方案", "warning": "需要避开的"}',
            "评估这份菜单：哪些推荐点、哪些要避开、怎么搭配更均衡。",
            image_bytes=data,
        )
        return ok(result)
    except Exception as exc:  # noqa: BLE001
        return err(50000, f"点菜评估失败：{exc}")


# ---------- ③ 烹饪助手 ----------
@app.post("/api/cooking/steps")
async def cooking_steps(dish_name: str = Form(...), ingredients: str = Form("")) -> dict[str, Any]:
    """分步烹饪流程。"""
    try:
        data = _llm.chat_json(
            "你是专业厨师，生成清晰可跟做的分步烹饪流程，每步简短口语化。只输出 JSON："
            + '{"dish": "...", "prep": ["备料..."], "steps": [{"text": "...", "minutes": 0, "tip": "..."}], "total_minutes": 0}',
            f"教我做「{dish_name}」。现有食材：{ingredients or '不限'}。",
        )
        return ok(data)
    except Exception as exc:  # noqa: BLE001
        return err(50000, f"烹饪流程生成失败：{exc}")


# ---------- ④ 配料/进口（食查查） ----------
@app.post("/api/label/check")
async def label_check(image: UploadFile = File(...)) -> dict[str, Any]:
    """拍配料表/营养成分表 → OCR 解读添加剂、糖盐钠、过敏原风险。"""
    data = await image.read()
    try:
        result = _llm.chat_json(
            "你是食品安全顾问。用户上传了食品包装配料表/营养成分表照片。"
            "解读添加剂用途、糖盐钠水平、过敏原，并按国标通俗解释。只输出 JSON："
            + '{"verdict": "推荐/谨慎/避雷", "score": 0-10, '
            + '"risks": [{"name": "添加剂/糖/盐/过敏原等", "level": "低/中/高", "reason": "通俗解释"}], '
            + '"good_points": ["..."], "summary": "一段话总结", "advice": "购买建议"}',
            "解读这张配料表的安全性。",
            image_bytes=data,
        )
        return ok(result)
    except Exception as exc:  # noqa: BLE001
        return err(50000, f"配料解读失败：{exc}")


# ---------- ⑤ 抽卡盲盒 ----------
_BLIND_BOX_POOL = [
    {"name": "番茄牛腩", "emoji": "🍅"}, {"name": "香菇滑鸡", "emoji": "🍄"},
    {"name": "清蒸鲈鱼", "emoji": "🐟"}, {"name": "麻婆豆腐", "emoji": "🌶️"},
    {"name": "虾仁蒸蛋", "emoji": "🥚"}, {"name": "蒜蓉油麦菜", "emoji": "🥬"},
    {"name": "山药排骨汤", "emoji": "🍲"}, {"name": "玉米胡萝卜炖排骨", "emoji": "🌽"},
]


@app.get("/api/blind-box")
async def blind_box() -> dict[str, Any]:
    """随机抽一道菜（LLM 生成做法，失败降级内置菜谱）。"""
    import random

    pick = random.choice(_BLIND_BOX_POOL)
    try:
        data = _llm.chat_json(
            "你是营养师和厨师。" + _GUIDE
            + "为「抽卡盲盒」结果生成趣味介绍与做法。只输出 JSON："
            + '{"name": "...", "emoji": "...", "rarity": "N/R/SR/SSR", "reason": "一句趣味抽卡文案", '
            + '"calories": 0, "ingredients": [{"name": "...", "amount": "..."}], "steps": ["..."], "nutrition_tip": "..."}',
            f"抽到的菜是「{pick['name']}」，随机给它一个稀有度（N/R/SR/SSR）和趣味文案。",
        )
        return ok(data)
    except Exception:  # noqa: BLE001
        return ok({
            "name": pick["name"], "emoji": pick["emoji"], "rarity": "SR",
            "reason": f"恭喜抽中「{pick['name']}」！均衡膳食的好选择～",
            "calories": 300, "ingredients": [{"name": pick["name"], "amount": "适量"}],
            "steps": ["备料洗净", "按家常做法烹制", "调味出锅"],
            "nutrition_tip": "荤素搭配，记得配一份蔬菜和主食。",
        })

