# 接口契约（阶段 2.3）

> 自己设计的 RESTful API，**不照抄对方路径**（对方是 `wx.cloud.callFunction`，我们走标准 REST）。
> 完整字段以阶段 3 的 FastAPI `/docs` 自动生成为准，本文件只定「契约骨架 + JSON 示例」。

## 0. 约定

- Base URL：`/api`
- 认证：Bearer Token（`Authorization: Bearer <token>`），除注册/登录外均需携带
- 响应统一包裹：
  ```json
  { "code": 0, "message": "ok", "data": { } }
  ```
  `code = 0` 成功；非 0 为错误码（40001 未登录、40002 无权限、50000 服务异常等，阶段 3 细化）。
- 分页统一：`?page=1&page_size=20`，返回 `{ items: [], total: n }`。

---

## 1. 认证 `auth`

### 1.1 注册 `POST /api/auth/register`
```jsonc
// 请求
{ "username": "13800000000", "password": "******", "nickname": "老板" }
// 响应 data
{ "user_id": 1, "token": "eyJhbGciOi..." }
```

### 1.2 登录 `POST /api/auth/login`
```jsonc
// 请求
{ "username": "13800000000", "password": "******" }
// 响应 data
{ "user_id": 1, "token": "eyJhbGciOi...", "expires_in": 604800 }
```

### 1.3 登出 `POST /api/auth/logout`
```jsonc
// 响应 data
{ "success": true }
```

---

## 2. 用户档案 `users`

### 2.1 获取/更新档案 `GET|PUT /api/users/me`
```jsonc
// GET 响应 data（PUT 请求体同此结构）
{
  "user_id": 1,
  "nickname": "老板",
  "gender": "male",               // male/female/unknown
  "birth_year": 1995,
  "height_cm": 175,
  "weight_kg": 70,
  "activity_level": "moderate",   // sedentary/light/moderate/heavy
  "goal": "balanced",             // lose_fat/gain_muscle/maintain/balanced
  "allergies": ["花生", "海鲜"]
}
```

### 2.2 获取/更新营养目标 `GET|PUT /api/users/me/targets`
```jsonc
// 响应/请求体 data
{
  "daily_calories": 2000,
  "protein_g": 60, "fat_g": 50, "carbs_g": 280, "fiber_g": 25,
  "ingredient_variety_target": 12
}
```

---

## 3. 食材库 `ingredients`

### 3.1 列表（支持搜索）`GET /api/ingredients?keyword=鸡&category=肉蛋&page=1`
```jsonc
// 响应 data
{
  "items": [
    {
      "ingredient_id": 101,
      "name": "鸡胸肉",
      "category": "肉蛋",
      "per_100g": { "calories": 133, "protein_g": 24.6, "fat_g": 3.1, "carbs_g": 0, "fiber_g": 0 },
      "unit_weight_g": 100
    }
  ],
  "total": 1
}
```

### 3.2 详情 `GET /api/ingredients/{ingredient_id}`
（返回 3.1 单条结构）

---

## 4. 食物识别 `recognize`（核心 AI 链路）

### 4.1 识别食物 `POST /api/recognize/food`
```jsonc
// 请求（multipart/form-data）
//   image: 图片文件
//   meal_type: "lunch"      （可选，默认 lunch）
//   people_count: 1          （可选，默认 1）
// 响应 data（对照对方 analysisData 重新组织）
{
  "task_id": 1001,
  "meal_type": "lunch",
  "people_count": 1,
  "foods": [                          // 识别出的食物（对应对方 foodList）
    {
      "name": "番茄炒蛋",
      "category": "蔬果",
      "weight_g": 200,
      "confidence": 0.92,
      "is_primary": false,
      "nutrition": { "calories": 240, "protein_g": 14, "fat_g": 18, "carbs_g": 8, "fiber_g": 2 }
    }
  ],
  "summary": {                        // 汇总（对应对方 mainNutrition + calories）
    "calories": 240,
    "protein_g": 14, "fat_g": 18, "carbs_g": 8, "fiber_g": 2
  },
  "balance_score": 7.5,               // 均衡指数 0-10（自定义算法）
  "happiness_index": 8.0,             // 快乐指数 0-10（自定义算法）
  "comment": "这一餐蛋白质充足，蔬菜可以再加一份。"  // 膳食评价（对应 dietComment）
}
```

### 4.2 修正识别结果 `POST /api/recognize/{task_id}/correct`
```jsonc
// 请求 data
{
  "foods": [ { "name": "番茄炒蛋", "weight_g": 250, "category": "蔬果" } ]
}
// 响应 data
{ "task_id": 1001, "status": "corrected" }
```

### 4.3 识别历史 `GET /api/recognize/tasks?page=1`
```jsonc
// 响应 data
{ "items": [ { "task_id": 1001, "status": "done", "created_at": "2026-12-13T12:00:00Z", "foods": [...] } ], "total": 10 }
```

---

## 5. 餐食记录 `meals`

### 5.1 记录一餐 `POST /api/meals`
```jsonc
// 请求 data（两种来源：识别结果或手填）
{
  "meal_date": "2026-12-13",
  "meal_type": "lunch",               // breakfast/lunch/dinner/snack
  "source": "recognition",            // recognition/manual/clone
  "recognition_task_id": 1001,        // source=recognition 时必填
  "people_count": 1,
  "items": [                          // 手填时提供；识别时可由后端从 task 生成
    { "ingredient_id": 101, "name": "鸡胸肉", "weight_g": 150 }
  ]
}
// 响应 data
{ "meal_id": 2001 }
```

### 5.2 今日餐食 `GET /api/meals/today`
```jsonc
// 响应 data
{
  "meals": [
    {
      "meal_id": 2001,
      "meal_type": "lunch",
      "source": "recognition",
      "items": [
        { "name": "番茄炒蛋", "category": "蔬果", "weight_g": 200,
          "calories": 240, "protein_g": 14, "fat_g": 18, "carbs_g": 8, "fiber_g": 2 }
      ]
    }
  ]
}
```

### 5.3 按日期查询 `GET /api/meals?date=2026-12-13`
（结构同 5.2，多日期则 `meals` 数组更长）

### 5.4 删除一餐 `DELETE /api/meals/{meal_id}`
```jsonc
{ "success": true }
```

### 5.5 一键复刻上一餐 `POST /api/meals/{meal_id}/clone`
```jsonc
// 响应 data
{ "meal_id": 2002 }
```

---

## 6. 营养汇总 `nutrition`

### 6.1 今日营养汇总 `GET /api/nutrition/summary`
```jsonc
// 响应 data（对照对方首页指标卡 + 营养明细）
{
  "date": "2026-12-13",
  "actual": { "calories": 680, "protein_g": 45, "fat_g": 25, "carbs_g": 120, "fiber_g": 18 },
  "target": { "calories": 2000, "protein_g": 60, "fat_g": 50, "carbs_g": 280, "fiber_g": 25 },
  "achievement": {                     // 达成率，report_flow 现算
    "calories": 34, "protein_g": 75, "fat_g": 50, "carbs_g": 43, "fiber_g": 72
  },
  "balance_score": 7.5,
  "happiness_index": 8.0,
  "ingredient_variety": { "current": 5, "target": 12, "percent": 42 }  // 食材多样性
}
```

### 6.2 历史趋势 `GET /api/nutrition/history?days=7`
```jsonc
// 响应 data
{
  "items": [
    { "date": "2026-12-13", "calories": 680, "balance_score": 7.5, "happiness_index": 8.0 },
    { "date": "2026-12-12", "calories": 1850, "balance_score": 8.2, "happiness_index": 8.5 }
  ]
}
```

---

## 7. 二期接口（占位，阶段 3 末再补细节）

| 模块 | 接口 | 说明 |
|---|---|---|
| 冰箱 | `GET /api/fridge/ingredients` | 冰箱食材列表 |
| 冰箱 | `POST /api/fridge/ingredients` | 拍照/手填录入食材 |
| 冰箱 | `GET /api/fridge/expiry-alert` | 临期提醒 |
| 菜谱 | `POST /api/chef/recognize` | 拍照识菜（复用 recognize_flow） |
| 菜谱 | `GET /api/chef/recipes?ingredient=xxx` | 菜谱推荐 |
| 菜谱 | `GET /api/chef/recipes/{id}/steps` | 分步烹饪流程 |
| 知识 | `GET /api/knowledge?keyword=xxx` | 知识检索（接 Milvus） |

---

## 8. 错误码约定（骨架）

| code | 含义 |
|---|---|
| 0 | 成功 |
| 40001 | 未登录 / token 失效 |
| 40002 | 无权限 |
| 40003 | 参数校验失败 |
| 40400 | 资源不存在 |
| 50000 | 服务异常 |
| 50001 | 识别失败（图片无法解析/无食物） |

---

## 9. 与对方接口的对照（说明设计意图）

| 对方（CloudBase 云函数） | 我方（REST） | 说明 |
|---|---|---|
| `saveNutritionAnalysis` | `POST /api/recognize/food` + `POST /api/meals` | 对方把识别+保存合一，我方拆成「识别」与「记餐」两步，支持修正后再记 |
| `getNutritionHistory` | `GET /api/nutrition/history` | 同义 |
| `getHomeAI` / `getUserNutritionStats` | `GET /api/nutrition/summary` | 对方首页 AI 聚合，我方收敛为一个汇总接口 |
| `cloneMealData` | `POST /api/meals/{id}/clone` | 同义 |
| `updateUserInfo` | `PUT /api/users/me` | 同义 |
| `getFridgeIngredients` | `GET /api/fridge/ingredients` | 二期 |
