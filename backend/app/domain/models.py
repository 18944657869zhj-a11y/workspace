"""领域模型：营养事实、食材、分类。

阶段 3 第一步的纯逻辑数据模型，供营养换算与食材库查询使用。
MVP 只取五大营养素（热量/蛋白/脂肪/碳水/纤维），维生素矿物质留 extra。
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class Category(str, Enum):
    """食材四大分类（由对方 12 种分类收敛而来）。"""

    STAPLE = "staple"                 # 谷薯
    VEGETABLE_FRUIT = "vegetable_fruit"  # 蔬果
    MEAT_EGG = "meat_egg"             # 肉蛋
    OTHER = "other"                   # 其他（豆奶坚果菌菇等）

    @property
    def label(self) -> str:
        # 枚举值转中文展示名，供前端与营养文本使用
        return {
            Category.STAPLE: "谷薯",
            Category.VEGETABLE_FRUIT: "蔬果",
            Category.MEAT_EGG: "肉蛋",
            Category.OTHER: "其他",
        }[self]


class NutritionFacts(BaseModel):
    """营养事实（每 100g，或已换算到某克重）。"""

    model_config = ConfigDict(extra="forbid")

    calories: float = Field(ge=0, description="热量 kcal")
    protein_g: float = Field(default=0.0, ge=0, description="蛋白质 g")
    fat_g: float = Field(default=0.0, ge=0, description="脂肪 g")
    carbs_g: float = Field(default=0.0, ge=0, description="碳水化合物 g")
    fiber_g: float = Field(default=0.0, ge=0, description="膳食纤维 g")
    extra: dict[str, float] = Field(default_factory=dict, description="其他营养素（钙/铁/维生素等）")

    def scale(self, factor: float) -> "NutritionFacts":
        """按比例缩放（克重换算：factor = 克重 / 100）。"""
        return NutritionFacts(
            calories=self.calories * factor,
            protein_g=self.protein_g * factor,
            fat_g=self.fat_g * factor,
            carbs_g=self.carbs_g * factor,
            fiber_g=self.fiber_g * factor,
            extra={k: v * factor for k, v in self.extra.items()},
        )

    def __add__(self, other: "NutritionFacts") -> "NutritionFacts":
        """逐项求和（聚合多条目）。"""
        # extra 里可能含双方各自的微量营养素，按键合并求和
        merged_extra = dict(self.extra)
        for k, v in other.extra.items():
            merged_extra[k] = merged_extra.get(k, 0.0) + v
        return NutritionFacts(
            calories=self.calories + other.calories,
            protein_g=self.protein_g + other.protein_g,
            fat_g=self.fat_g + other.fat_g,
            carbs_g=self.carbs_g + other.carbs_g,
            fiber_g=self.fiber_g + other.fiber_g,
            extra=merged_extra,
        )

    def round(self) -> "NutritionFacts":
        """按约定精度取整：热量取整，四大营养素保留 1 位小数。"""
        return NutritionFacts(
            calories=round(self.calories),
            protein_g=round(self.protein_g, 1),
            fat_g=round(self.fat_g, 1),
            carbs_g=round(self.carbs_g, 1),
            fiber_g=round(self.fiber_g, 1),
            extra={k: round(v, 2) for k, v in self.extra.items()},
        )


class Ingredient(BaseModel):
    """食材（食材库条目）。"""

    model_config = ConfigDict(extra="forbid")

    id: int
    name: str
    aliases: list[str] = Field(default_factory=list)
    category: Category
    per_100g: NutritionFacts
    unit_weight_g: float = Field(default=100.0, gt=0, description="常用单份重量（克重估算兜底）")
    source: str = Field(default="《中国食物成分表》近似值")

    @property
    def searchable_names(self) -> list[str]:
        """参与名称匹配的所有名字：标准名 + 别名。"""
        return [self.name, *self.aliases]
