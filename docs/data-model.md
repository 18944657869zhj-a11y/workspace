# 数据模型设计（阶段 2.2）

> 依据 `docs/api-inventory.md` 的返回字段作参照，重新组织成自己的表结构。
> 原则：**不抄对方字段名**，按自己后端需要设计；字段拿不准的标「待定」。
> 数据库：MySQL（阶段 3 选型已定），下表用「逻辑表 + 建议列」描述，不含建表 DDL（代码阶段再写）。

## 0. 设计要点

1. **营养数据拆两层**：食材库（静态，每 100g 营养）+ 餐食记录（动态，含克重），识别结果落库前先换算成「克重 × 每 100g」。
2. **每日汇总可算**：不做冗余汇总表，用 `meal_records` 按天聚合即时算，除非数据量大再引入缓存。
3. **识别结果可修正**：识别任务记录保留「原始识别」和「人工修正后」两份，便于学习对比与迭代模型。
4. **字段命名**：全用 `snake_case`，语义自明，避免照搬 `ChineseName`/`dailyIntakePercentage` 这类对方命名。

---

## 1. 用户 `users`

| 列 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | 自增主键 |
| username | varchar | 登录名（手机号或用户名） |
| password_hash | varchar | 密码哈希（不存明文） |
| nickname | varchar | 昵称 |
| gender | enum | male / female / unknown |
| birth_year | smallint | 出生年（算年龄） |
| height_cm | decimal | 身高 |
| weight_kg | decimal | 体重 |
| activity_level | enum | 久坐/轻度/中度/重度（影响热量基准） |
| goal | enum | 减脂 / 增肌 / 维持 / 均衡 |
| allergies | json | 过敏原列表（如 花生、海鲜） |
| created_at / updated_at | datetime | 时间戳 |

> 营养基准（每日该吃多少）由 `height_cm/weight_kg/age/gender/activity_level/goal` 计算，或存到 `user_targets`。

## 2. 用户营养目标 `user_targets`（可选，按用户个性化）

| 列 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | |
| user_id | bigint FK | → users.id |
| daily_calories | int | 每日热量目标 kcal |
| protein_g / fat_g / carbs_g / fiber_g | decimal | 四大营养素目标 |
| extra_targets | json | 其他（维生素/矿物质/钙铁锌等）按需扩展 |
| ingredient_variety_target | int | 食材多样性目标（默认 12） |

> 对照对方的 `defaultDailyIntake`（蛋白质 60g、碳水 280g…），我们按用户特征动态算，不写死。

## 3. 食材库 `ingredients`

静态营养表，识别后按克重换算的基准。

| 列 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | |
| name | varchar | 食材名（如 鸡胸肉） |
| aliases | json | 别名（如 鸡胸、chicken breast），识别归一化用 |
| category | enum | 谷薯 / 蔬果 / 肉蛋 / 其他（对应对方 12 种分类） |
| per_100g | json | 每 100g 营养：`{calories, protein, fat, carbs, fiber, ...}` |
| unit_weight_g | decimal | 常用单份重量（如 一个鸡蛋 ≈ 50g），用于克重估算 |
| source | varchar | 数据来源（自建/膳食指南/公开库） |
| created_at / updated_at | datetime | |

> 这份表是 `recognize_flow` 的「匹配营养表」节点输入，也是阶段 3 首要任务（`scripts/ingest_kb.py` 入库）。

## 4. 识别任务 `recognition_tasks`

一次拍照识别 = 一条任务，解耦「识别」与「落库记餐」。

| 列 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | |
| user_id | bigint FK | → users.id |
| image_url | varchar | 上传图片存储路径 |
| raw_result | json | 大模型原始识别输出（食材名 + 置信度 + 克重估算） |
| corrected_result | json | 人工修正后结果（可为空，未修正时 = raw） |
| status | enum | pending / done / corrected / failed |
| model_name | varchar | 用的哪个识别模型（便于对比） |
| created_at | datetime | |

> 保留 `raw_result` 是学习用途：对比「模型识别」vs「人工修正」，为阶段 4 验收和后续调优留证据。

## 5. 餐食记录 `meal_records`

一条记录 = 一顿饭，内含多个食材条目。

| 列 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | |
| user_id | bigint FK | → users.id |
| meal_date | date | 用餐日期 |
| meal_type | enum | breakfast / lunch / dinner / snack |
| source | enum | recognition / manual / clone（识别/手填/复刻） |
| recognition_task_id | bigint FK | 可空，若来源是识别则关联 → recognition_tasks.id |
| people_count | int | 用餐人数（默认 1，多人分摊） |
| created_at / updated_at | datetime | |

## 6. 餐食条目 `meal_items`

一顿饭里的单个食材/菜品，营养已换算到克重。

| 列 | 类型 | 说明 |
|---|---|---|
| id | bigint PK | |
| meal_record_id | bigint FK | → meal_records.id |
| ingredient_id | bigint FK | 可空，→ ingredients.id（手填没匹配到食材库时为空） |
| name | varchar | 条目名（食材名或菜名，如「番茄炒蛋」） |
| category | enum | 谷薯/蔬果/肉蛋/其他 |
| weight_g | decimal | 克重 |
| calories | decimal | 换算后热量 kcal |
| protein_g / fat_g / carbs_g / fiber_g | decimal | 换算后四大营养素 |
| extra_nutrition | json | 其他营养素（维生素/矿物质/钙等） |
| is_primary | bool | 是否为菜品主食材（对应对方 `configuration`） |

> 营养字段冗余存一份换算结果，是为了「看历史」不用反查食材库；食材库改了不影响已记的餐。

## 7. 每日汇总（派生，非必须落库）

由 `meal_records` + `meal_items` 按 `meal_date` 聚合即时计算：

```
当日总热量 = Σ meal_items.calories
当日蛋白质 = Σ meal_items.protein_g  ...（脂肪/碳水/纤维同理）
达成率 = 实际 / user_targets.*
均衡指数 balance_score = f(各营养素达成率)   ← 自定义算法
快乐指数 happiness_index = f(达成率, 多样性) ← 自定义算法
食材多样性 = distinct(category 覆盖) 对照 ingredient_variety_target
```

> 若未来查询频繁，可加 `daily_summaries` 表缓存，MVP 先不建（YAGNI）。

---

## 8. 实体关系（ER 概要）

```
users 1──N user_targets         （一人一份目标，也可 1─1）
users 1──N meal_records         （一人的多餐）
users 1──N recognition_tasks    （一人的多次识别）
meal_records 1──N meal_items    （一餐多食材）
ingredients 1──N meal_items     （一个食材被多次引用，可空 FK）
recognition_tasks 1──1 meal_records（识别→记餐，可空）
```

---

## 9. 与对方字段的映射（仅作「为什么这样设计」的说明）

| 对方字段（参照） | 我方设计 | 理由 |
|---|---|---|
| `defaultDailyIntake`（写死 60g 蛋白等） | `user_targets` 按用户特征动态算 | 更合理，个性化 |
| `foodList[]` 含 `weight_value/weight_unit/food_type` | `meal_items` 的 `weight_g/category` | 统一克重与分类枚举 |
| `mainNutrition` 五大营养素 + `dailyIntakePercentage` | `meal_items` 存绝对值，百分比由 `report_flow` 现算 | 绝对值是事实，百分比是派生 |
| `balanceScore` / `happinessIndex` | 不落库，`report_flow` 现算 | 避免冗余 |
| `ingredientVariety{current,target,percent}` | `report_flow` 从 `meal_items.category` 聚合 | 可算 |
| `analysisId`（识别结果单独存一份历史） | `recognition_tasks` + `meal_records` 分离 | 识别与记餐解耦，支持人工修正 |
