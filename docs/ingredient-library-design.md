# 食材库 + 营养换算逻辑设计（阶段 3.1）

> 阶段 3 第一步：纯逻辑，先能「算」。作为 `recognize_flow` 的下游节点（匹配营养表 → 克重换算）。
> 本步骤不接 MySQL、不接 LangGraph、不接识别模型，只把「食材库数据 + 营养换算」这条纯逻辑链路立起来并测通。
> 数据来源见 `docs/ingredient-data-sources.md`。

## 1. 目标与范围

- 目标：给定「食材名 + 克重」能算出该食材的营养值；给定「多个食材条目」能聚合出一餐/一天的总营养。
- 范围外（后续步骤）：数据库落库（`infra/`）、LangGraph 编排（`workflows/`）、识别模型、FastAPI 路由。
- 验收：单元测试覆盖「克重换算」和「聚合」两条核心逻辑，跑通即算完成。

## 2. 领域模型（Pydantic v2）

### 2.1 营养事实 `NutritionFacts`

每 100g（或已换算）的营养，MVP 只取五大项，维生素/矿物质留 `extra`：

| 字段 | 类型 | 单位 | 说明 |
|---|---|---|---|
| `calories` | float | kcal | 热量 |
| `protein_g` | float | g | 蛋白质 |
| `fat_g` | float | g | 脂肪 |
| `carbs_g` | float | g | 碳水化合物 |
| `fiber_g` | float | g | 膳食纤维 |
| `extra` | dict | — | 其他营养素（钙/铁/维生素等，MVP 先空） |

### 2.2 食材 `Ingredient`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | 自增主键 |
| `name` | str | 食材名（如「鸡胸肉」） |
| `aliases` | list[str] | 别名（如「鸡胸」「鸡胸肉」「chicken breast」） |
| `category` | Category | 谷薯 / 蔬果 / 肉蛋 / 其他（对应对方 12 种分类收敛为 4 大类） |
| `per_100g` | NutritionFacts | 每 100g 营养基准 |
| `unit_weight_g` | float | 常用单份重量（克重估算用，如鸡蛋≈50g） |
| `source` | str | 数据来源标注 |

### 2.3 分类枚举 `Category`

`STAPLE`(谷薯) / `VEGETABLE_FRUIT`(蔬果) / `MEAT_EGG`(肉蛋) / `OTHER`(其他)。中文标签对外展示用「谷薯 / 蔬果 / 肉蛋 / 其他」。

## 3. 营养换算逻辑（纯函数）

### 3.1 克重换算 `scale_to_weight`

```
换算值 = per_100g 值 × (克重 / 100)
```

- 热量、营养素分别按比例缩放，结果保留约定精度：热量取整（kcal），四大营养素保留 1 位小数。
- `extra` 同样按比例缩放（MVP 多为空，规则一致）。

### 3.2 聚合 `aggregate`

把多个「已换算到克重」的条目按营养素逐项求和，得到一餐/一天的汇总 `NutritionFacts`。

### 3.3 克重估算 `estimate_weight`

识别结果可能只给食材名、不给克重时，用 `unit_weight_g` 兜底（如「鸡蛋」按 50g）。后续由识别模型输出克重时覆盖此兜底值。

## 4. 食材库查询

- 加载：从 `data/ingredients/common_ingredients.json` 读入内存（后续 `scripts/ingest_kb.py` 落 MySQL）。
- 匹配：支持「名称精确匹配」和「别名/关键词模糊匹配」，命中唯一时返回，多命中时返回候选列表（供识别结果归一化选择）。
- 归一化：识别模型输出的食材名（如「chicken breast」「鸡胸」）→ 通过别名命中到库里标准 `name`。

## 5. 内置食材数据

- 首批 **50 种常见食材**，覆盖四类：谷薯（主食）、蔬果、肉蛋、豆奶坚果及其他。
- 每条含 `name` + `aliases` + `category` + `per_100g{calories, protein_g, fat_g, carbs_g, fiber_g}` + `unit_weight_g` + `source`。
- `source` 统一标「《中国食物成分表》近似值」，学习用途，后续可与 USDA 交叉校验。

## 6. 目录落位

```
app/
├── domain/
│   └── models.py            # NutritionFacts / Ingredient / Category
├── services/
│   ├── nutrition_calc.py    # scale_to_weight / aggregate / estimate_weight
│   └── ingredient_repo.py   # 加载 JSON + 名称/别名匹配
data/
└── ingredients/
    └── common_ingredients.json
tests/
└── test_nutrition_calc.py
```

> 与计划目录（`modules/` + `workflows/`）的关系：本步先落 `domain/`（数据模型）与 `services/`（换算/查询纯逻辑），它们是后续 `workflows/recognize_flow.py` 的节点函数来源；`modules/`、`infra/`、`core/` 在接数据库与路由时再补。
