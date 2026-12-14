# 功能清单（阶段 2.1）

> 来源：`apk/STRUCTURE.md`（57 页面 / 9 分包 / 16 组件）+ `docs/api-inventory.md`（约 80 云函数）。
> 目的：把「别人的功能」翻译成「我要复刻什么」，按优先级分级。
> 原则：只复刻核心功能与数据结构，不要求 UI 一致；商业/合规/社交部分跳过。

## 分级口径

| 级别 | 含义 | 判断依据 |
|---|---|---|
| **MVP** | 先做，串通主链路 | 计划钦定的「拍照识别 → 三餐记录 → 每日汇总」核心闭环 |
| **二期** | 有价值，但非主链路 | 冰箱/菜谱/历史趋势/知识，依赖 MVP 的识别与营养库 |
| **暂不做** | 商业/合规/社交/成本高 | 饭圈、KYC、付费、后台、华为登录 |

---

## 一、MVP（先做）

主链路：**拍照识别食物 → 输出营养 → 记一餐 → 今日营养汇总**。

| # | 功能 | 对应原页面 | 对应云函数（参照） | 核心逻辑 | 备注 |
|---|---|---|---|---|---|
| M1 | 拍照识别食物 | `nutrition/photo` | （上传 + 识别，见 M2） | 上传图片 → 多模态识别食材 + 克重估算 | 阶段 3 用现成大模型 API |
| M2 | 营养分析结果 | `nutrition/analysis` → `result` | `saveNutritionAnalysis` | 识别结果 → 匹配营养表 → 按克重换算 → 算均衡/快乐指数 | 返回结构参照 `analysisData` |
| M3 | 三餐记录 | `record/record` + `home` 三餐区 | `cloneMealData`（一键复刻） | 选餐次 → 挂接识别结果或手填食材 → 落库 | 支持「一键复刻上一餐」 |
| M4 | 每日营养汇总 | `home/home` 首页 | `getHomeAI` / `getUserNutritionStats` | 聚合当日营养素 → 对照目标 → 算达成率 | 蛋白质/碳水/脂肪/纤维/热量 |
| M5 | 均衡指数 / 快乐指数 | `home` 指标卡 | （前端/后端算，待定） | 自定义算法，输出 0-10 分数 | 算法自定，不抄 |
| M6 | 食材多样性目标（12 种） | `home` 每日小目标 | （前端聚合） | 统计当日食材分类覆盖，目标 12 种 | 谷薯/蔬果/肉蛋/其他 |
| M7 | 用户基础档案 | `register/complete` | `updateUserInfo` | 身高/体重/年龄/性别/目标 → 影响营养基准 | 决定 `defaultDailyIntake` |
| M8 | 登录注册（简化） | `login` / `register` | `login` / `authAccount` | 自建账号体系（手机号或用户名密码） | 不做 KYC、不做华为登录 |

> MVP 验收（对照阶段 4）：拿一张菜的照片 → 识别出食材 + 克重 → 换算营养 → 记一餐 → 看今日汇总，数值与膳识家「效果相当」即可。

---

## 二、二期

| # | 功能 | 对应原页面 | 对应云函数（参照） | 说明 |
|---|---|---|---|---|
| T1 | 冰箱管家 | `fridge/list` `photo` `analysis` | `saveFridgeIngredient` `getFridgeIngredients` `getFridgeExpiryAlert` | 拍照录入食材、临期提醒，复用 M1 识别链路 |
| T2 | 菜谱推荐 / 烹饪助手 | `chef/*` | `saveFavoriteRecipe` 等收藏族 | 拍照识菜 → 推菜谱 → 分步烹饪流程 |
| T3 | 营养历史与趋势 | `nutrition/list` `history/*` | `getNutritionHistory` `getUserNutritionStats` | 历史列表、按天/周聚合的趋势图 |
| T4 | 知识库 | `knowledge/*` | `getDailyKnowledge` `getKnowledgeList` | 膳食知识，二期可接向量检索（Milvus） |
| T5 | 每日推荐 / 个性化 | `recommend` `ingredient` | `getHomeAI` | 结合用户档案 + 时令推荐 |

---

## 三、暂不做（明确跳过）

| 模块 | 原功能 | 跳过理由 |
|---|---|---|
| 饭圈社交 | 动态/发帖/评论/点赞/关注/私信/举报 | 社交非核心，成本高，学习价值低 |
| KYC 实名 | `kyc` / `kyc-basic` / `kyc-profile` | 合规部分，学习复刻无意义 |
| 付费订阅 | `subscription-management` `purchase-modal` `lifetime-modal` 微信/苹果内购 | 涉及真实支付，明确不做 |
| 管理后台 | `profile/admin/*` 4 页 | 商业运营功能，非核心 |
| 华为账号登录 | `huawei-auth` | 第三方生态，简化跳过 |
| 推送 | `bindPushDevice` 等 | 二期再评估，非主线 |

---

## 四、MVP 的功能依赖图

```
用户档案(M7) ──┐
              ├─→ 营养基准（defaultDailyIntake）
识别图片(M1) ─┤
              └─→ 营养分析(M2) ─→ 三餐记录(M3) ─→ 每日汇总(M4) ─→ 均衡/快乐指数(M5)
                                                                      └→ 食材多样性(M6)
```

一句话：**M7 决定「每天该吃多少」，M1+M2 产出「这餐吃了什么有多少营养」，M3 把结果攒起来，M4/M5/M6 汇总成「吃得好不好」的反馈。**

---

## 五、与阶段 3 技术选型的衔接

- M1/M2 的识别 → `recognize_flow`（LangGraph：上传 → 识别 → 匹配营养表 → 克重换算 → 结果）
- M3 → `meal_flow`（记餐 → 落库 → 更新汇总）
- M4/M5/M6 → `report_flow`（读取 → 聚合 → 对照目标 → 算指数 → 报告）
- 三条 workflow 正好覆盖 MVP 全部功能，二期在 `fridge`/`chef` 模块复刻同样的识别链路即可。
