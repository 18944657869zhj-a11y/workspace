# 膳识家（AI 饮食管家）差异分析与上线级改造计划

## Goal Description

本计划对比当前代码库（`backend/` 与 `frontend-vue/`）与参考文档（[翟浩君-膳识家-项目表述.html](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/翟浩君-膳识家-项目表述.html) 及 [膳识家_AI饮食管家_项目深度解析.html](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/膳识家_AI饮食管家_项目深度解析.html)）中的架构与功能设计，梳理当前「学习复刻 MVP」到「可上线生产级产品」之间的核心差距，并制定分阶段可落地的技术改造方案。

---

## 现状与目标差异分析（Gap Analysis）

当前后端已有 FastAPI + LangGraph + MySQL + Milvus 基础骨架与 25 个通过的单元测试，前端已有 Vue 3 四个主 Tab 与 7 个覆盖层外壳；但距离参考文档及「可上线」标准仍有以下关键差距：

| 模块 / 维度 | 当前实现现状 | 参考文档 / 上线目标 | 差距评级 |
| :--- | :--- | :--- | :---: |
| **用户与鉴权体系** | 无登录/注册、无 JWT；`meals`/`fridge_items` 全库共享，无 `user_id` 隔离 | 完整账号体系 + JWT 鉴权 + 个人健康档案（身高/体重/年龄/目标/过敏原/忌口）+ 多用户数据隔离 | **P0 阻塞** |
| **个性化膳食方案** | **完全缺失**（无表、无接口、无流程） | BMR/TDEE 计算目标 → 忌口硬约束 + 口味软偏好 → 并行编排一日/一周食谱 → 热量校验 → 单餐替换 | **P0 核心** |
| **食查查（配料表）** | [kitchen/service.py](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/backend/app/modules/kitchen/service.py#L132-L145) 单次 `invoke_vision_json` 直出 JSON | 版面/OCR 抽取 + 国标添加剂词典归一 + **用户过敏原/忌口规则级硬拦截（LangGraph 条件边）** + 糖盐钠阈值规则 | **P0 安全** |
| **每日营养目标与周报** | [nutrition/service.py](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/backend/app/modules/nutrition/service.py#L17) 写死 2000kcal；无历史趋势与周报；前端 [RecordPage.vue](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/frontend-vue/src/components/pages/RecordPage.vue) 静态假数据 | 按用户档案动态算目标；近 7 天/30 天营养趋势图表 + AI 营养周报复盘；一键复刻上一餐 | **P1 重要** |
| **冰箱管家** | 支持基础增删查 + 清库存菜谱文本生成 | 增加拍照识别批量入库、临期主动预警接口与角标、做菜后库存扣减联动 | **P1 重要** |
| **RAG 检索与知识库** | [rag/retriever.py](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/backend/app/rag/retriever.py) 实现 Dense + BM25 加权检索 | 增加 Reranker 重排与低相关性阈值拒答（防越界）；扩充 GB 2760 添加剂、食物成分表与慢病膳食数据 | **P1 重要** |
| **前端完善度** | [ProfilePage.vue](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/frontend-vue/src/components/pages/ProfilePage.vue)、[RecordPage.vue](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/frontend-vue/src/components/pages/RecordPage.vue) 大量 `comingSoon`；接口失败静默切 `mock*` 假数据 | 登录注册流、档案编辑页、真实周报与趋势图、错误提示与重试、图片上传前压缩、隐私政策/免责声明页 | **P0 阻塞** |
| **高并发与工程化** | 无 Redis 缓存、无限流、无图片大小/格式校验、无 Alembic 迁移、无容器化编排 | Redis 分层缓存（档案/高频RAG/食材库）、用户级限流、异步后台任务、Docker Compose 一键部署、健康探针 | **P0 上线** |

---

## User Review Required / Open Questions

> [!IMPORTANT]
> 在开始编码前，请确认以下 4 个关键架构与产品边界决策，这会直接影响后续实现方式：
>
> 1. **鉴权与登录方式**：上线 Web/H5 版采用「手机号/用户名 + 密码 + JWT（Access/Refresh Token）」是否满足？还是需要接入微信登录/短信验证码？
> 2. **食查查 OCR 方案**：参考文档中使用 `PaddleOCR` 做版面定位 + 文字识别，再用大模型解读。本地/服务器部署是否接受引入 `PaddleOCR`（包体积较大、需 CPU/GPU 资源），还是优先采用「多模态大模型精确抽取 JSON + 后端词典/过敏原规则引擎硬拦截」的轻量高精度方案？
> 3. **基础设施组件范围**：本地开发与上线环境（Windows / WSL / 云服务器）是否已准备好 **MySQL + Redis + Milvus**？对于 Reranker，是部署本地 `bge-reranker` 模型，还是调用 DashScope `gte-rerank` API？
> 4. **商业化与运营模块**：参考文档中的「饭票额度控制 / 会员订阅 / 饪意门 CPS 导购 / B 端管理后台」，本次上线目标是否**只做核心 C 端饮食功能**（顶多保留简单的每日免费次数限额），还是需要一并实现管理后台？

---

## Proposed Changes

建议分 **3 个阶段** 推进，确保每一步都可独立运行与验收：

### Phase 1：用户体系、数据隔离与核心闭环补齐

打通「用户登录 → 健康档案 → 动态营养目标 → 记餐 → 真实趋势与周报」主链路。

#### [NEW] `backend/app/modules/auth/` (`router.py`, `service.py`, `schemas.py`, `security.py`)
- 实现注册、登录、获取当前用户、JWT 签发与校验依赖 `get_current_user`。
- 密码使用 `passlib` / `bcrypt` 哈希存储。

#### [NEW] `backend/app/modules/profile/` (`router.py`, `service.py`, `schemas.py`)
- 新增 `users` 与 `user_profiles` 表（含身高、体重、年龄、性别、活动水平、健康目标 `减脂/控糖/三高/备孕/均衡`、过敏原 `allergens`、忌口 `avoid_foods`、口味偏好）。
- 实现 **Mifflin-St Jeor** 公式计算 BMR/TDEE 及三大营养素每日目标区间，替换 `nutrition/service.py` 中的写死常量 `_TARGET`。

#### [MODIFY] `backend/app/infra/tables.py` & `meals` / `fridge` / `nutrition`
- 为 `meals`、`fridge_items` 增加 `user_id` 外键与索引，所有查询与写入强制按 `current_user.id` 隔离。
- 新增 `GET /api/meals/history`、`POST /api/meals/{meal_id}/clone`（一键复刻上一餐）、`GET /api/nutrition/trend?days=7`、`POST /api/nutrition/weekly-report`（AI 营养周报生成与持久化）。

---

### Phase 2：AI 核心能力升级与安全硬边界

对齐参考文档的核心技术亮点，解决「安全红线」与「膳食方案缺失」问题。

#### [NEW] `backend/app/workflows/label_flow.py`（升级食查查）
重构 [kitchen/service.py](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/backend/app/modules/kitchen/service.py#L132) 的 `check_label` 为 5 节点 LangGraph 状态机：
```mermaid
flowchart LR
    A[extract: 视觉/OCR抽取配料与营养表] --> B[normalize: 国标添加剂词典三级归一]
    B --> C[allergen: 用户过敏原/忌口硬拦截]
    C -->|命中严格禁忌| E[END: 直接输出红色高危警示]
    C -->|未命中| D[evaluate: 糖盐钠阈值规则分级]
    D --> F[explain: 生成通俗解读与辣评]
    F --> E
```
- 复合配料括号极性展开（如区分「含花生」与「不含花生」），命中严格禁忌直接阻断，禁止模型输出软化话术。

#### [NEW] `backend/app/modules/meal_plan/`（个性化膳食方案）
- 新增 `meal_plans` 与 `meal_plan_items` 表。
- 实现 LangGraph 方案编排工作流：读取档案与营养目标 → 注入冰箱库存快照（只读摘要）与硬约束/软偏好 → 按天 `asyncio.gather` 并行生成一日/一周食谱 → 热量偏差（±10%）与食材多样性（日 12 种/周 25 种）校验 → 支持单餐替换并重算差额。

#### [MODIFY] `backend/app/modules/fridge/` & `backend/app/rag/retriever.py`
- 冰箱管家：新增 `POST /api/fridge/recognize`（拍照批量识别食材入库）与 `GET /api/fridge/alerts`（临期/已过期统计）。
- RAG 检索：在 Dense + BM25 召回后接入 Reranker 重排与低分阈值过滤（低于阈值直接拒答或提示依据不足），并在 `data/raw/kb/` 补充国标添加剂与常见慢病膳食规范。

---

### Phase 3：生产级工程化、前端打磨与上线部署

#### [MODIFY] 缓存、限流与文件安全（`backend/app/infra/redis.py`, `backend/app/common/`）
- **Redis 分层缓存**：用户档案缓存（更新时主动失效）、高频 RAG 问答二级缓存、食材营养字典本地/Redis 缓存。
- **限流与防刷**：基于 Redis 滑动窗口的用户级/IP 级限流中间件（重点保护视觉识别、膳食方案、知识问答等高成本 LLM 接口）。
- **上传校验与异常治理**：限制图片大小（如 ≤ 5MB）与 MIME 白名单（`jpeg/png/webp`），统一结构化错误码，完善 `/health`（检查 MySQL、Redis、Milvus 连通性）。

#### [MODIFY] `frontend-vue/` 上线级交互改造
- 新增登录/注册页与首次引导档案填写弹窗；请求头自动携带 `Authorization: Bearer <token>`，401 自动跳转登录。
- 区分「真离线/服务异常提示」与演示数据，移除生产模式下的静默 `mock*` 假数据回退。
- 联调 `RecordPage.vue`（真实 7 天均衡/快乐指数趋势折线图 + 营养周报入口）与 `ProfilePage.vue`（个人档案编辑、隐私政策与免责声明真实页面）。
- 前端上传图片前做 Canvas 等比压缩（长边 ≤ 1600px），大幅降低上传耗时与 VLM Token 消耗。

#### [NEW] 部署与数据库迁移（`backend/alembic/`, `Dockerfile`, `docker-compose.yml`, `nginx.conf`）
- 引入 Alembic 管理 MySQL 表结构变更，替代 `create_all`。
- 提供 `docker-compose.yml` 一键编排前端 Nginx、FastAPI（多 worker）、MySQL、Redis，并附带生产 `.env.example` 配置说明。

---

## Verification Plan

### Automated Tests
1. **后端单元与集成测试**：
   - `cd backend; .\.venv\Scripts\python.exe -m pytest`
   - 覆盖：JWT 鉴权与跨用户数据隔离、BMR/TDEE 计算、食查查过敏原硬拦截与括号极性测试（含「含花生」vs「不含花生」）、膳食方案热量校验、RAG 阈值拒答、限流触发 `429`。
2. **前端构建校验**：
   - `cd frontend-vue; npm run build` 确保零编译错误。

### Manual Verification
1. **核心用户全链路验收**：注册 → 填写健康档案（含花生过敏）→ 拍配料表测试硬拦截 → 拍餐食识别并记一餐 → 查看动态营养汇总与 7 天趋势 → 生成个性化膳食方案并替换其中一餐 → 冰箱拍照录入与临期清库存菜谱。
2. **容器化上线演练**：通过 `docker compose up -d` 启动全套服务，验证 `/health` 返回全绿、多用户并发请求下缓存命中与限流生效。
