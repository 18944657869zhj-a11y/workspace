# 接口与数据结构逆向（阶段 1.1 静态）

> 来源：`apk/wxapkg/` 内 193 个 js 文件的静态分析（grep + 上下文提取）。
> 边界：仅作功能与字段设计参照，不调用、不重放膳识家后端。
> 状态：字段拿不准处标「待抓包确认」，不编造。

## 0. 关键结论（先看这里）

1. **架构是腾讯云 CloudBase（TCB）**，业务接口全部走 `wx.cloud.callFunction({name:"云函数名", data:{...}})`，不是传统 REST。
   - 生产环境：`7373-ssj-prod-9gg1vbtrff697621-1364854162.tcb.qcloud.la`（36 处引用）
   - 官方域名：`www.dayongai.com`（10 处，估计是官网/落地页）
   - 另外出现 Ark 火山引擎 `ark.cn-beijing.volces.com`（36 处）——**AI 多模态识别大概率接的是火山方舟（豆包/Doubao）大模型 API**，待抓包确认
2. **鉴权是自定义 token**：本地 `setStorageSync("authToken")` + `tokenExpiresAt`，云函数入参里显式带 `token`。不是纯微信登录态。
3. **本地存储键**（Storage）：`authToken`、`tokenExpiresAt`、`userInfo`、`userPreferences`、`nutritionPlan`、`kycDraft`、`ingredientAnalysis`、`fridgeIngredientDetail`、`homeAIData`、`dailyKnowledgeData`、`selectedIngredients` 等。
4. **未混淆**：云函数名、字段名全是可读英文，静态就能挖全。

## 1. 云函数全量清单（约 80 个，按模块归类）

> 命中次数 = 源码里出现次数，2 为基线（一写一读），越高越核心。

### 1.1 登录 / 账号 / 支付 / 合规

| 云函数 | 命中 | 说明 |
|---|---|---|
| `login` | 2 | 登录 |
| `logout` | 2 | 登出 |
| `authAccount` | 10 | 账号鉴权（`action` 驱动：`completeNew` 完成注册 / `bindVerifiedPhone` 绑定手机） |
| `exchangePhoneNumber` | 2 | 微信手机号换取 |
| `verifyInviteCode` | 2 | 邀请码校验 |
| `updateUserInfo` | 6 | 更新用户资料 |
| `deleteUser` | 2 | 注销账号 |
| `getInviterData` | 2 | 邀请人数据 |
| `trackRegisterStep` | 4 | 注册漏斗埋点 |
| `getRegisterFunnel` | 2 | 注册漏斗数据（后台） |
| `adminUpdateUser` | 2 | 后台改用户 |
| `logSensitiveOperation` | 2 | 敏感操作日志 |
| `logError` | 12 | 错误日志 |
| `getWeChatPayParams` | 4 | 微信支付下单参数 |
| `getWechatContractPayParams` | 8 | 微信签约支付参数 |
| `getWechatContractStatus` | 12 | 签约状态查询 |
| `terminateWechatContract` | 2 | 解除签约 |
| `syncWechatSubscriptionConsent` | 2 | 订阅授权同步 |
| `getWechatSubscriptionStatus` | 2 | 订阅状态查询 |
| `verifyApplePurchase` | 2 | 苹果内购校验 |
| `prepareApplePurchase` | 2 | 苹果内购准备 |
| `diagnoseIapState` | 2 | 内购状态诊断 |

### 1.2 营养识别（核心 AI 链路 ①）

| 云函数 | 命中 | 说明 |
|---|---|---|
| `saveNutritionAnalysis` | 2 | 保存营养分析结果（入参含完整 `analysisData`） |
| `getNutritionAnalysisList` | 6 | 营养分析历史列表 |
| `getNutritionHistory` | 10 | 营养历史（高频） |
| `updateNutritionAnalysis` | 2 | 更新分析 |
| `deleteNutritionAnalysis` | 2 | 删除分析 |
| `setNutritionTop` | 2 | 置顶 |

### 1.3 冰箱（核心 AI 链路 ②）

| 云函数 | 命中 | 说明 |
|---|---|---|
| `getFridgeIngredients` | 4 | 冰箱食材列表 |
| `getFridgeExpiryAlert` | 4 | 临期提醒 |
| `saveFridgeIngredient` | 2 | 保存冰箱食材 |
| `batchDeleteFridgeIngredients` | 2 | 批量删除 |

### 1.4 厨师 / 菜谱（核心 AI 链路 ③）

| 云函数 | 命中 | 说明 |
|---|---|---|
| `saveFavoriteRecipe` | 2 | 收藏菜谱 |
| `getFavoriteRecipe` | 2 | 收藏菜谱列表 |
| `deleteFavoriteRecipe` | 2 | 取消收藏 |
| `saveFavoriteCookingFlow` | 2 | 收藏烹饪流程 |
| `deleteFavoriteCookingFlow` | 2 | 取消收藏流程 |
| `saveFavoriteRecommend` | 2 | 收藏推荐 |
| `deleteFavoriteRecommend` | 2 | 取消收藏推荐 |

### 1.5 首页 AI / 知识 / 天气

| 云函数 | 命中 | 说明 |
|---|---|---|
| `getHomeAI` | 2 | 首页 AI 内容（入参 `dateKey`，返回 `weeklyChallenges` + `data`） |
| `saveHomeAI` | 2 | 保存首页 AI |
| `getDailyKnowledge` | 2 | 每日知识 |
| `saveDailyKnowledge` | 2 | 保存每日知识 |
| `getKnowledgeList` | 2 | 知识列表 |
| `getWeather` | 8 | 天气（高频） |
| `saveFeatureHistory` | 10 | 功能使用历史（高频埋点） |
| `getFeatureHistoryList` | 2 | 功能历史列表 |
| `getFeatureHistoryDetail` | 2 | 功能历史详情 |
| `getUserDailyStats` | 2 | 用户每日统计 |
| `getUserNutritionStats` | 4 | 用户营养统计 |
| `cloneMealData` | 4 | 复制一餐数据（「一键复刻」） |

### 1.6 饭圈（社交，复刻暂不做）

| 云函数 | 命中 | 说明 |
|---|---|---|
| `getCirclePosts` | 4 | 动态列表 |
| `getCirclePostDetail` | 6 | 动态详情 |
| `saveCirclePost` | 2 | 发帖 |
| `updateCirclePost` | 2 | 改帖 |
| `deleteCirclePost` | 2 | 删帖 |
| `toggleLike` | 4 | 点赞 |
| `toggleCommentLike` | 2 | 评论点赞 |
| `toggleFollow` | 8 | 关注 |
| `toggleFavorite` | 2 | 收藏 |
| `getCircleComments` | 2 | 评论列表 |
| `addCircleComment` | 2 | 发评论 |
| `deleteCircleComment` | 2 | 删评论 |
| `getCircleRelations` | 2 | 关注关系 |
| `getPersonalCirclePosts` | 4 | 个人动态 |
| `getCircleNotifications` | 4 | 通知列表 |
| `markCircleNotificationsRead` | 6 | 已读 |
| `reportContent` | 2 | 举报 |
| `reportCircleExposure` | 2 | 曝光埋点 |
| `deletePostImage` | 2 | 删图 |

### 1.7 分享 / 推送 / 其他

| 云函数 | 命中 | 说明 |
|---|---|---|
| `saveShareSnapshot` | 2 | 保存分享快照 |
| `updateShareImage` | 2 | 更新分享图 |
| `getShareResult` | 2 | 分享结果 |
| `updateSelectedBuddy` | 2 | 更新陪练伙伴 |
| `bindPushDevice` | 2 | 绑定推送设备 |
| `unbindPushDevice` | 2 | 解绑 |
| `registerNotificationDevice` | 2 | 注册通知设备 |
| `unregisterNotificationDevice` | 2 | 注销通知设备 |
| `sendPushPoc` | 2 | 推送测试 |
| `reportAppActivity` | 2 | App 活动上报 |

> 注：`n`、`e` 两个单字母命中是压缩后的变量名，非真实云函数名。

---

## 2. 核心数据结构（静态还原）

### 2.1 营养分析结果（`saveNutritionAnalysis` 的 `analysisData` + 结果页 PAGE_DATA）

这是最核心的数据模型，复刻时作为自己 `recognize` 返回结构的参照。

```jsonc
{
  "mealType": "午餐",              // 餐次：早餐/午餐/晚餐
  "analysisDate": "2025-08-01",
  "analysisTime": "14:00",
  "peopleCount": 1,               // 用餐人数
  "balanceScore": 8.5,            // 均衡指数（0-10）
  "happinessIndex": 9.5,          // 快乐指数
  "nutritionComponents": {
    "mainNutrition": {            // 五大核心营养素
      "protein":   { "ChineseName": "蛋白质",   "value": 45,  "unit": "g", "dailyIntakePercentage": 75 },
      "fiber":     { "ChineseName": "膳食纤维", "value": 18,  "unit": "g", "dailyIntakePercentage": 60 },
      "carbs":     { "ChineseName": "碳水化合物","value": 120, "unit": "g", "dailyIntakePercentage": 85 },
      "fat":       { "ChineseName": "脂肪",     "value": 25,  "unit": "g", "dailyIntakePercentage": 40 }
    },
    "calories": { "ChineseName": "热量", "value": 680, "unit": "kcal" },
    "vitamins": {},               // 维生素（待抓包确认字段）
    "minerals": {},               // 矿物质（待抓包确认字段）
    "otherThreeItem": []
  },
  "defaultDailyIntake": {         // 每日推荐摄入量基准（完整营养表）
    "dailyCalories": 2000,
    "protein": 60, "fiber": 25, "carbs": 280, "fat": 50,
    "vitaminA": 750, "vitaminB1": 1.3, "vitaminB2": 1.2, "vitaminC": 100,
    "vitaminD": 10, "vitaminE": 14, "vitaminB9": 400,
    "calcium": 800, "iron": 14, "magnesium": 350, "phosphorus": 700,
    "potassium": 2000, "sodium": 2000, "zinc": 10,
    "betaCarotene": 1500, "omega3": 250, "cholesterol": 300
  },
  "currentCalorie": 680,
  "caloriePercentage": 0,
  "allergyRisk": "",              // 过敏风险提示
  "contraindication": "",         // 禁忌提示
  "foodList": [],                 // 识别出的食物列表（见 2.2）
  "images": [],                   // 原始图片
  "dietComment": "在获得美味的同时，兼顾了营养和膳食平衡…",  // 膳食评价文案（AI 生成）
  "ingredientVariety": { "current": 0, "target": 12, "percent": 0 },  // 食材多样性（目标 12 种）
  "nutrientsFocusItems": [],      // 需关注的营养素 [{name, dailyIntake}]
  "analysisId": null              // 保存后返回
}
```

### 2.2 食物条目（`foodList` / `foodNutritionList` 的元素）

- 从 `weight`、`foodName`、`nutritionComponents.calories`、`food_type`、`configuration`、`weight_value`、`weight_unit`、`unit_weight`、`oil_content` 等字段可见，单条食物至少含：
  - `name` / `foodName`：食材名
  - `weight_value` + `weight_unit`（或 `unit_weight`）：份量
  - `food_type`：食材分类（对应「谷薯/蔬果/肉蛋/其他」）
  - `configuration`：主要食材（用于菜品类）
  - `oil_content`：汤汁含油量（菜品类特有）
  - `nutritionComponents.calories`：热量
- **字段名待抓包确认**：`foodNutritionList` 是识别返回的完整结构，静态只看到映射逻辑，完整字段需抓包。

### 2.3 首页 AI 返回（`getHomeAI`）

- 入参：`{ dateKey: "YYYY-MM-DD", token }`
- 返回：`{ success, weeklyChallenges: [...], data: {...} }`（`weeklyChallenges` 是本周挑战，`data` 待抓包确认）

### 2.4 鉴权（`authAccount`）

- 入参 `action` 枚举（已见两值）：
  - `completeNew` + `ticket`：完成新用户注册
  - `bindVerifiedPhone` + `token` + `phoneTicket`：绑定已验手机号
- 返回含 `success` / `data.bound` / `data.token`

---

## 3. 三条核心 AI 链路的静态还原

| 链路 | 页面流 | 关键云函数 | 上传方式 |
|---|---|---|---|
| ① 营养识别 | nutrition/photo → analysis → result | `saveNutritionAnalysis` + `getNutritionAnalysisList` | 图片上传（`wx.uploadFile`，待确认上传到哪个云函数/存储） |
| ② 冰箱 | fridge/photo → analysis | `saveFridgeIngredient` + `getFridgeIngredients` | 同上 |
| ③ 菜谱 | chef/recipe-photo → food-check | `saveFavoriteRecipe`（收藏）+ 识别（函数名待抓包确认） | 同上 |

**识别模型线索**：`ark.cn-beijing.volces.com`（火山方舟）出现 36 次，与多模态识别强相关，待抓包确认实际模型与调用参数。

---

## 4. 待抓包确认清单（阶段 1.2 要补的）

1. 图片上传的目标：`wx.uploadFile` 的 URL 是云存储 `cloud://` 还是火山方舟直传？
2. 识别请求的真实载荷：图片 + 哪些参数（餐次？人数？）
3. `foodNutritionList` 完整字段（每个食物有哪些营养素、结构如何）
4. `getHomeAI` 返回的 `data` 完整结构
5. `vitamins` / `minerals` / `otherThreeItem` 的实际字段
6. `dietComment`（膳食评价）是后端 AI 生成还是前端模板
7. 火山方舟调用是否走云函数中转（避免前端暴露 key）
8. 均衡指数/快乐指数的计算规则（前端算还是后端算）

---

## 5. 复刻映射（对方 → 我方，仅字段参照）

| 膳识家概念 | 我方设计（阶段 2/3 落地） |
|---|---|
| `saveNutritionAnalysis` | `POST /api/recognize/food` |
| `getNutritionHistory` | `GET /api/nutrition/history` |
| `getFridgeIngredients` | `GET /api/fridge/ingredients` |
| `defaultDailyIntake` | 食材营养库 + 用户目标 |
| `balanceScore` / `happinessIndex` | 自己定义的均衡/快乐指数算法 |
| `ingredientVariety` (12 种) | 每日食材多样性目标 |
| `authAccount` | 自己的 `POST /api/auth/*` |
