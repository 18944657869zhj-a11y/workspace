"""冰箱库存共享字典：分类与存放位置。

后端拍照识别、接口校验、助手写链路与提示词统一从这里取枚举；
前端唯一对应文件是 `frontend-vue/src/fridge-utils.js`，两边口径保持一致。
"""

from __future__ import annotations

LEFTOVER_CATEGORY = "剩菜"
DEFAULT_CATEGORY = "其他"

# 冰箱分类唯一字典
FRIDGE_CATEGORIES = ("谷薯", "蔬果", "肉蛋", "豆奶", LEFTOVER_CATEGORY, DEFAULT_CATEGORY)
# 普通食材可选分类（剩菜由 item_type=leftover 单独表达）
INGREDIENT_CATEGORIES = tuple(c for c in FRIDGE_CATEGORIES if c != LEFTOVER_CATEGORY)

DEFAULT_LOCATION = "冷藏"
LOCATIONS = ("冷藏", "冷冻", "常温")

# 兼容模型或用户常用的旧说法
_CATEGORY_ALIASES = {"蔬菜": "蔬果", "水果": "蔬果"}


def normalize_fridge_category(category: object, item_type: str = "ingredient") -> str:
    """归一冰箱分类：剩菜强制「剩菜」，旧说法合并「蔬果」，非法值归「其他」。"""
    if item_type == "leftover":
        return LEFTOVER_CATEGORY
    text = str(category or "").strip()
    text = _CATEGORY_ALIASES.get(text, text)
    return text if text in INGREDIENT_CATEGORIES else DEFAULT_CATEGORY
