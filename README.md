# 膳识家（复刻）

面向 C 端的 AI 饮食管家。依据膳食指南，把「买、存、吃、复盘」串成一条闭环：拍照识餐与营养换算、冰箱库存与临期、个性化膳食方案、食查查过敏原拦截、营养周报，以及带写确认卡的健康助手。

本仓库是学习复刻实现：Vue 3 H5 + FastAPI 单体，不是原小程序的云函数架构。社交、支付、管理后台、导购跳转未做。

当前实现以代码为准。`docs/` 里早期阶段文档（功能清单、数据模型草案）部分已过时。

## 技术栈

| 层 | 选型 |
| --- | --- |
| 前端 | Vue 3、Vite、marked / DOMPurify / Mermaid |
| 后端 | Python 3.11+、FastAPI、SQLAlchemy、Pydantic Settings |
| 智能体 | LangChain、LangGraph（MySQL checkpoint） |
| 模型 | 主模型 DeepSeek（DashScope OpenAI 兼容）、多模态 Qwen、本机 Ollama `qwen2.5:1.5b` |
| 数据 | MySQL、Redis、Milvus（dense + BM25）、RabbitMQ（可降级为本机执行） |
| 知识库 | MinerU 解析 PDF、Ollama `qwen3-embedding:0.6b`、可选 `gte-rerank-v2` |
| 观测 | Langfuse（可选）、TurnLedger；观测栈用 Docker Compose `obs` profile |

## 功能

主链路：**登录建档 → 拍照/手填记餐 → 今日营养汇总 → 方案与周报复盘**。

| 模块 | 做什么 | AI |
| --- | --- | --- |
| 账号与档案 | 注册 / 登录 / 体验账号；身高体重、目标、过敏原、忌口、口味；Mifflin-St Jeor 算 BMR/TDEE | 否 |
| 识餐与营养 | 多模态识别食材与克重，匹配食材库，按每 100g 换算五大营养素；手填走同一套换算 | 是 |
| 三餐记录 | 记一餐、今日记录、历史、一键复刻、逻辑删除 | 否 |
| 每日汇总 | 按档案动态目标算达成率、均衡指数、食材多样性 | 否 |
| 营养趋势 / 周报 | 近 N 天趋势；生成并保存 7 天周报 | 周报含模型总结 |
| 膳食方案 | 按档案约束预览一日/一周方案，确认后保存，可单餐替换 | 是 |
| 冰箱管家 | 手动或拍照入库、临期预警、批量删除、清库存菜谱 | 拍照识别用多模态 |
| 吃什么 / 烹饪 | 结合冰箱与档案流式出菜谱、换一道菜、分步烹饪 | 是 |
| 点餐评估 | 拍菜单，评估菜品搭配 | 是 |
| 食查查 | 配料表视觉抽取 → 国标添加剂归一 → 过敏原/忌口硬拦截 → 糖盐钠分级解读 | 是 |
| 抽卡盲盒 | 本地随机抽菜，不调模型 | 否 |
| 食韵 | 按日期稳定取一条古籍菜谱 | 否 |
| 膳食知识 | RAG 问答；检索分低于阈值拒答 | 是 |
| 健康助手 | 对话改数据须经确认卡；长期记忆可增删改与待确认 | 是 |
| 使用记录 | 功能调用留痕，可回看生成结果 | 否 |

前端四个 Tab：三餐、四季、食韵、我的；底栏中间是健康助手。首页快捷入口：冰箱管家、吃什么呢、烹饪助手、配料/进口、抽卡盲盒。

明确不做：饭圈社交、KYC、付费订阅、管理后台、微信/华为登录。首页「饭票」目前是展示数字。

## 架构

```
frontend-vue  (Vite :5173，/api 与 /health 代理到 :8000)
        │
        ▼
backend/main.py  FastAPI
  ├─ modules/*     按业务域：auth / profile / recognize / meals / nutrition
  │                meal_plan / fridge / kitchen / knowledge / shiyun
  │                assistant / usage
  ├─ agents/*      助手图：理解 → 安全门 → 预取 → 写流程 / 专科 Agent
  ├─ tools/*       助手工具（查询 + 受守卫的写工具）
  ├─ rag/*         父子块检索与知识入库
  ├─ domain/*      营养换算、食材目录
  └─ infra/*       MySQL、Redis、Outbox、任务队列、checkpoint
```

接口约定：`/api`，除注册登录和体验登录外需 `Authorization: Bearer <token>`；响应 `{ code, message, data }`，`code = 0` 成功。健康检查：`GET /health`（探测 MySQL / Redis / Milvus）。

### 助手图

每轮只做一次意图理解，下游只读结果：

```
understand → safety_gate → prefetch → write_exec
                                   ↘ agent_model ⇄ agent_tools → END
```

意图判定顺序：硬边界（医疗拒答等）→ 整句寒暄 → 主模型结构化理解（intent + 写动作 + 槽位）。BERT 在启动时预热，当前生产路径不以 BERT 作为最终路由。

专科由 `SkillSpec` 注册：`guide`、`fridge_status`、`meals`、`nutrition`、`profile`、`meal_plan`、`kitchen`、`shiyun`、`chitchat`、`label`、`refuse_or_handoff`。查询轮去掉写工具；改档案/冰箱/记餐/方案等走确认卡（批准 / 编辑 / 取消），提交前实时对账。SSE 事件：`delta` / `interrupt` / `result` / `done`。

会话：MySQL 全量账本、Redis 最近窗口、LangGraph checkpoint 三套隔离键都带 `user_id`。长期记忆分用户偏好与助手笔记两通道，受字符上限约束。

### 食查查

`extract → normalize → allergen`。过敏原或严格忌口命中时由程序直接出最严结论并结束，不交给模型改写。未命中再走 `evaluate → explain`。过敏原和忌口从当前用户档案注入，前端参数不能放宽。

### RAG

父块进 MySQL，约 500 字子块进 Milvus。检索用 dense 0.9 / BM25 0.1 加权融合，低于 `rag_min_score`（默认 0.45）拒答。当前集合 `shanshijia_knowledge_v3`，语料为成人高血压 / 高脂血症 / 糖尿病 / 肥胖食养指南。GB 2760 等国标未入库。

### 食材库

`backend/data/ingredients/common_ingredients.json`：50 种常见食材，含标准名、别名、四分类（`staple` / `vegetable_fruit` / `meat_egg` / `other`）、每 100g 五大营养素、默认份重。营养值为《中国食物成分表》近似值，供学习换算。MySQL `ingredients` 表为空时回落到这份 JSON。

## 目录

```
workspace/
├── frontend-vue/          Vue 3 前端
├── backend/
│   ├── main.py            FastAPI 入口
│   ├── app/               业务、助手、RAG、基础设施
│   ├── data/              食材 JSON、食韵语料
│   ├── scripts/           建库、导入食材、建知识库、评测 RAG
│   ├── tests/             pytest
│   ├── evaluation/        助手意图黄金集与评测
│   └── training/intent/   BERT 意图训练产物（启动预热用）
├── docker-compose.yml     MySQL / Redis / Milvus / RabbitMQ / Attu
├── deploy/                RabbitMQ 插件、观测栈配置
└── docs/                  早期设计与助手重构文档
```

## 本地启动

依赖：Docker、Python 3.11+、Node.js、本机 Ollama（小模型与 embedding）、DashScope API Key。

### 1. 基础设施

在 `workspace` 目录：

```bash
docker compose up -d
```

默认端口：MySQL `3307`、Redis `6380`、Milvus `19530`、RabbitMQ `5672` / 管理台 `15672`、Attu `3001`。观测栈按需：`docker compose --profile obs up -d`（Grafana `3002`）。

本机 Ollama 需已拉取：

```bash
ollama pull qwen2.5:1.5b
ollama pull qwen3-embedding:0.6b
```

### 2. 后端

```bash
cd backend
# 复制 .env.example 为 .env，填 DASHSCOPE_API_KEY、DATABASE_URL 等
python -m venv .venv
.venv\Scripts\activate
pip install uv
uv sync
.venv\Scripts\python.exe scripts\init_database.py
.venv\Scripts\python.exe scripts\import_ingredients.py
.venv\Scripts\python.exe scripts\seed_additives.py
.venv\Scripts\uvicorn.exe main:app --reload --host 127.0.0.1 --port 8000
```

知识库（可选，需 `MINERU_API_KEY`）：

```bash
.venv\Scripts\python.exe scripts\build_kb.py
```

OpenAPI：http://127.0.0.1:8000/docs

### 3. 前端

```bash
cd frontend-vue
npm install
npm run dev
```

浏览器打开 http://127.0.0.1:5173 。可用「体验账号」登录。VS Code / Cursor 可用复合启动「膳识家: 前后端」。

## 测试与评测

```bash
cd backend
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m evaluation.run --intent-only
.venv\Scripts\python.exe scripts\eval_rag.py
```

意图黄金集：`backend/evaluation/datasets/assistant_intent.jsonl`。阈值见同目录 `thresholds.json`（默认召回 0.85，医疗拒答与食查查召回要求 1.0）。

## 接口一览

| 域 | 路径 |
| --- | --- |
| 鉴权 | `POST /api/auth/register` `login` `demo`；`GET /api/auth/me` |
| 档案 | `GET` / `PUT /api/profile` |
| 识别 | `POST /api/recognize/food` `manual` |
| 记餐 | `POST /api/meals`；`GET /today` `history`；`POST /{id}/clone`；`DELETE /{id}` |
| 营养 | `GET /api/nutrition/summary` `advice` `trend`；`POST /weekly-report` |
| 方案 | `POST /api/meal-plan/preview` `save`；`GET /latest`；单餐替换 preview / apply |
| 冰箱 | 列表、临期、增改删、拍照识别草稿、批量入库/删除、清库存菜谱 |
| 厨房 | 菜谱 SSE、换菜、烹饪步骤 SSE、点餐评估、食查查、盲盒 |
| 知识 | `POST /api/knowledge/ask` |
| 食韵 | `GET /api/shiyun` |
| 助手 | 流式对话、确认卡 resume、会话、长期记忆 |
| 使用记录 | `POST` / `GET` / `DELETE /api/usage/records` |

## 相关文档

| 文件 | 内容 |
| --- | --- |
| `docs/assistant-agent-refactor-plan.md` | 助手意图驱动重构方案 |
| `docs/assistant-test-contract.md` | 助手测试契约（产品行为 vs 规则快照） |
| `docs/ingredient-library-design.md` | 食材库与营养换算 |
| `docs/ingredient-data-sources.md` | 食材与知识来源 |
| `docs/feature-list.md` 等 | 早期复刻阶段文档，与当前代码不完全一致 |
