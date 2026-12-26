---
name: assistant-p0-and-resource-pools
overview: 在原有 P0 流式短事务、全局 Agent 信号量、httpx/SQLAlchemy 连接池改造基础上，补充 MQ 接入盘点与落地：优先将助手回合后摘要/长期记忆反思迁移到 Redis Streams 异步任务队列，明确其他功能接入 MQ 的边界与后续扩展。
todos:
  - id: p0-session-provider
    content: 新增 SessionProvider 并在工具层改为按次短会话
    status: pending
  - id: p0-stream-tx
    content: 重构助手流式短事务并移除路由外层长会话
    status: pending
    dependencies:
      - p0-session-provider
  - id: agent-semaphore
    content: 实现可配置 Agent 信号量并接入两个流式路由
    status: pending
    dependencies:
      - p0-stream-tx
  - id: pools-config
    content: 配置 httpx 单例连接池与 SQLAlchemy 同步连接池参数
    status: pending
  - id: mq-after-turn
    content: 新增 Redis Streams 任务队列并迁移回合后摘要/记忆反思
    status: pending
    dependencies:
      - p0-stream-tx
  - id: verify-all
    content: 补齐单测并运行后端全量测试与前端构建
    status: pending
    dependencies:
      - agent-semaphore
      - pools-config
      - mq-after-turn
---

## 用户需求

在已删除非流式助手接口、仅保留两个 SSE 流式接口（`chat/stream`、`resume/stream`）的基础上，完成并发与资源治理改造，并盘点、接入值得使用 MQ 的功能。

## 核心功能

- **P0 流式短事务**：解决流式对话期间长期持有数据库会话与未提交事务的问题；LLM 等待期间不占数据库连接；用户消息进入图执行前提交，客户端断开不回滚。
- **全局 Agent 并发限制**：通过可配置信号量限制全站同时执行的 Agent 请求数量；超限时返回可读提示，不无限排队。
- **HTTP 连接池**：为 LangChain `ChatOpenAI` 注入单例 `httpx` 客户端，显式配置连接数上限、keepalive 与分层超时，保留 90 秒级流式读取能力。
- **数据库连接池**：在同步 SQLAlchemy 引擎上显式配置 `pool_size`、`max_overflow`、`pool_timeout`、`pool_recycle`，不做 AsyncEngine 全量迁移。
- **MQ 接入盘点与落地**：盘点全部功能是否适合 MQ；本期将助手回合后摘要/长期记忆反思迁移到 Redis Streams 异步任务队列，Redis 不可用时降级为现有后台线程；记录其他功能的接入结论与边界。
- **验证**：新增 P0、信号量、连接池、MQ 相关测试，后端全量测试与前端构建通过。

## 技术栈

- 后端：Python 3.14 + FastAPI + LangGraph + 同步 SQLAlchemy(MySQL) + 现有 Redis 客户端（`redis>=8.2.1`）
- MQ：Redis Streams（不引入 Celery/RabbitMQ 新依赖，Redis 未配置自动降级）
- HTTP 连接池：`httpx.Client` / `httpx.AsyncClient` 单例注入 `ChatOpenAI`
- 不迁移 AsyncEngine

## 实施方案

### 1. P0：流式助手短事务与 SessionProvider

- `app/infra/db.py` 增加 `SessionProvider` 与 `open_session(provider)`：provider 兼容现有 `Session`（`nullcontext`，测试用）或 `session_scope`（生产用）；每个短会话保持“成功提交、异常回滚、finally 关闭”。
- 工具层改造：`build_assistant_tools(session_or_provider, user_id)` 支持两种输入；`tools/*.py` 各工具改为在工具执行体内部通过 `with open_session(provider) as session:` 获取短会话，查询/写入完成即释放连接；`guard_write` 与 `run_write` 经 `invoke_tool` 调用原始工具时同样使用 provider，确认前不落库。
- `AssistantService` 改造：
- `chat_stream` / `resume_stream` 按阶段使用短事务，不跨 `await` 持有 Session；
- `_begin_turn` 拆分为：短会话读会话/历史/档案/记忆并转纯数据（row_id、previous/active workflow、packed messages 等，不返回跨会话 ORM 对象）；关闭会话后执行 `rewrite_packed_user`；最后短事务写入用户消息并提交；
- 图执行期间工具各自短事务；`interrupt` 的 `enrich_interrupt` 使用独立短事务；
- `_finish_turn` 独立短事务重新加载会话行并写助手消息、标题、工作流字段；
- `_schedule_after_turn` 不再依赖 `self.session`，后台任务使用独立会话；
- `resume_stream` 的 pending 查询、决策归一化、interrupt 补全、`_finish_turn` 均使用短事务。
- `assistant/router.py` 移除包住流式生成器的 `with session_scope()`；只保留 `_ensure_session` 所需短事务；保持两个流式路由。

### 2. 全局 Agent 并发信号量

- `config.py` 新增 `agent_max_concurrency: int = 20`、`agent_acquire_timeout_sec: float = 3.0`。
- 新增 `app/common/concurrency.py`：`AgentConcurrencyLimiter` 按当前事件循环惰性创建 `asyncio.Semaphore`，异步上下文 `slot()` 使用 `asyncio.wait_for(acquire(), timeout)`，退出 `release()`，超时返回 busy。
- 两个流式路由在消费生成器前获取 slot，`finally` 释放；超限返回 `error_event("当前咨询人数较多，请稍后再试", code=42900)`；与 Redis 按用户频率限流分工。

### 3. httpx 连接池

- `config.py` 新增：`llm_http_max_connections=100`、`llm_http_max_keepalive_connections=20`、`llm_http_connect_timeout_sec=5.0`、`llm_http_read_timeout_sec=90.0`、`llm_http_pool_timeout_sec=10.0`。
- `app/llm/chat.py` 提供 `@lru_cache` 单例 `httpx.Client` / `httpx.AsyncClient`，使用 `httpx.Limits` 与 `httpx.Timeout(connect=5, read=90, write=30, pool=10)`；注入 `ChatOpenAI(http_client=..., http_async_client=...)`，保留 `timeout` 与 90s 读取能力、`max_retries=1`、`enable_thinking=False`、模型 `@lru_cache` 单例；`ChatOllama` 不改。

### 4. SQLAlchemy 同步连接池

- `config.py` 新增 `db_pool_size=20`、`db_max_overflow=10`、`db_pool_timeout=30`、`db_pool_recycle=1800`。
- `app/infra/db.py` 的 `_ensure_engine` 将这些参数传入 `create_engine`；测试自建 SQLite 引擎不受影响。

### 5. MQ 盘点结论与本期接入

| 功能 | 是否接 MQ | 结论 |
| --- | --- | --- |
| 助手回合后摘要/长期记忆反思 | **本期接入** | 非实时、含 LLM 调用、当前 fire-and-forget 会丢任务；迁移到 Redis Streams |
| 膳食方案生成/预览/换菜 | 后续可接，本期暂不接 | 需前端改为任务轮询/进度与草稿恢复；本期先修其路由跨 `await` 长事务 |
| 营养周报 | 不接 | 单次 LLM 调用且失败有规则兜底，属即时短请求 |
| 菜谱/吃什么呢/烹饪助手 SSE | 不接 | 强实时流式交互 |
| 拍照识别/配料表/外卖单/冰箱拍照 | 不接 | 用户等待即时识别结果 |
| 知识问答/指南检索 | 不接 | 即时问答 |
| 功能使用记录写入 | 不接 | 前端已 fire-and-forget，单条轻量写入 |
| 助手核心对话与确认卡 | 不接 | 依赖 SSE 流式与 LangGraph HITL/checkpoint |


- MQ 实现方案：
- `app/infra/task_queue.py` 提供 Redis Streams 封装：`XADD` 入队、consumer group `XREADGROUP` 消费、`XACK`、pending 重试/死信、优雅停止；配置：`mq_enabled=True`、`mq_stream_key="ssj:tasks"`、`mq_consumer_group="ssj-workers"`、`mq_worker_concurrency=4`、`mq_max_retries=3`。
- `_schedule_after_turn` 先提交本轮账本，再优先入队 `after_turn` 任务（payload：`user_id`、`session_id`、`message`、`answer`、`intent`、`task_id`）；Redis 不可用或 `mq_enabled=False` 时回退现有 `asyncio.to_thread(run_after_turn, ...)`。
- MQ worker 在 `main.py` lifespan 启动/优雅停止；任务由独立短会话执行 `run_after_turn`（内部已有 `session_scope`）；用 `task_id`/已处理标记做幂等去重，重复消费不重复写记忆；任务失败不影响主回答。
- `meal_plan/router.py` 顺手把 `generate` / `preview` 外层跨 `await` 的 `session_scope` 改为阶段短事务，不改变接口返回。

## 架构与数据流

- 请求链路：`router`（限流 + Semaphore slot）→ `AssistantService.chat_stream/resume_stream`（短事务准备）→ `stream_assistant`（LangGraph，工具使用 provider 短会话）→ `_finish_turn`（短事务提交）→ 触发 `_schedule_after_turn` → Redis Streams `after_turn` 队列 → worker 独立短事务执行摘要/记忆反思。
- 资源隔离：数据库连接按需短会话 + 连接池上限；Agent 并发由 Semaphore 限制；LLM 外部连接由 httpx 单例连接池复用；非实时后台任务由 MQ 解耦。

## 目录结构

```
backend/
├── app/
│   ├── common/
│   │   └── concurrency.py                 # [NEW] AgentConcurrencyLimiter：按事件循环惰性创建 Semaphore，slot() 等待超时与释放
│   ├── core/
│   │   └── config.py                      # [MODIFY] 新增并发、httpx、SQLAlchemy 连接池、MQ 配置项
│   ├── infra/
│   │   ├── db.py                          # [MODIFY] SessionProvider/open_session；create_engine 显式连接池参数
│   │   └── task_queue.py                  # [NEW] Redis Streams 任务队列：入队/消费/ACK/重试/死信/降级
│   ├── llm/
│   │   └── chat.py                        # [MODIFY] 单例 httpx Client/AsyncClient 注入 ChatOpenAI，配置 Limits 与超时
│   ├── tools/
│   │   ├── assistant.py                   # [MODIFY] build_assistant_tools 支持 Session 或 SessionProvider
│   │   ├── fridge.py                      # [MODIFY] 工具内部使用 open_session(provider) 短会话
│   │   ├── meals.py                       # [MODIFY] 同上
│   │   ├── profile.py                     # [MODIFY] 同上
│   │   ├── nutrition.py                   # [MODIFY] 同上
│   │   ├── meal_plan.py                   # [MODIFY] 同上
│   │   ├── kitchen.py                     # [MODIFY] 按需改为 provider 短会话
│   │   ├── guide.py                       # [MODIFY] 按需改为 provider 短会话
│   │   ├── shiyun.py                      # [MODIFY] 按需改为 provider 短会话
│   │   └── memory.py                      # [MODIFY] 按需改为 provider 短会话
│   └── modules/
│       ├── assistant/
│       │   ├── router.py                  # [MODIFY] 移除流式外层 session_scope；接入 Semaphore 与 busy 错误事件
│       │   └── service.py                 # [MODIFY] chat_stream/resume_stream 阶段短事务；_schedule_after_turn 接入 MQ；run_after_turn 独立短会话
│       └── meal_plan/
│           └── router.py                  # [MODIFY] generate/preview 跨 await 长事务改阶段短事务
├── main.py                                # [MODIFY] lifespan 启动/停止 MQ worker
└── tests/
    ├── test_assistant_hitl.py             # [MODIFY] 适配流式短事务并补断连不丢用户消息测试
    ├── test_assistant_write.py            # [MODIFY] 确认短会话写流程不回归
    ├── test_assistant_memory.py           # [MODIFY] 适配短会话与 MQ 调度
    └── test_concurrency_and_pools.py      # [NEW] 信号量/httpx/连接池/MQ 入队、消费、重试、降级与幂等测试
```

## 验证策略

- P0：追踪 provider 会话打开/关闭次数，验证 LLM 流式等待期间无长会话；验证 `_begin_turn` 后用户消息已提交；模拟 GeneratorExit 后用户消息仍在；覆盖 `resume_stream` 短事务。
- 信号量：低并发配置下并发请求不超过上限；等待超时返回 42900 提示；结束后释放 slot；跨事件循环可正常创建。
- 连接池：断言 `ChatOpenAI` 注入的 httpx Limits/超时与配置一致且保持单例；断言 `_ensure_engine` 连接池参数生效。
- MQ：fake Redis 覆盖入队/消费/ACK/失败重试/死信/Redis 不可用降级；验证 `_schedule_after_turn` 优先入队且回退线程；worker 重复任务幂等。
- 全量回归：后端 `pytest`（当前 169 项 + 新增全部通过）、前端 `npm run build` 通过。