"""临时冒烟：5 个 AI 功能接口，跑完删除。"""
import json
import urllib.request

BASE = "http://127.0.0.1:8000/api"


def call(path, method="GET", body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=120).read())


# 冰箱：加 3 个食材（2 个临期）
call("/fridge/ingredients", "POST", {"name": "牛奶", "quantity": "1 盒", "location": "冷藏", "expiry_date": "2026-12-14", "category": "其他"})
call("/fridge/ingredients", "POST", {"name": "鸡蛋", "quantity": "3 个", "location": "冷藏", "expiry_date": "2026-12-15", "category": "肉蛋"})
call("/fridge/ingredients", "POST", {"name": "土豆", "quantity": "2 个", "location": "常温", "expiry_date": "2026-12-25", "category": "谷薯"})
r = call("/fridge/ingredients")["data"]
print("冰箱列表:", [(i["name"], i["state"], i["days_left"]) for i in r["items"]])

r = call("/fridge/clear-stock-recipes", "POST")
print("清库存:", r["code"], "来源:", r["data"].get("source"), "菜谱:", [x["name"] for x in r["data"].get("recipes", [])])

r = call("/what-to-eat/recipes", "POST", {"meal_type": "午餐", "people_count": 1})
print("吃什么:", r["code"], "菜谱:", [x["name"] for x in r["data"].get("recipes", [])])

r = call("/blind-box")
print("盲盒:", r["data"]["rarity"], r["data"]["emoji"], r["data"]["name"])
