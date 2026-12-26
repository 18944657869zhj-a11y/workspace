---
name: assistant-p0-and-resource-pools
overview: 在现有 P0 流式短事务、全局 Agent 信号量、httpx/SQLAlchemy 连接池与 RabbitMQ 多任务队列计划基础上，本期同步实现 Outbox 本地消息表：与助手回答同事务写 outbox，由 relay 可靠投递 RabbitMQ，保障“DB 提交后任务不丢”。
todos:
  - id: p0-session-provider
    content: 新增 SessionProvider 与 open_session，并改造工具层按次短会话
    status: pending
  - id: p0-stream-tx
    content: 重构助手流式短事务与路由外层长会话，修复 meal_plan 跨 await 长事务
    status: pending
    dependencies:
      - p0-session-provider
  - id: agent-semaphore
    content: 实现 AgentConcurrencyLimiter 并接入两个流式路由的超时与提示
    status: pending
    dependencies:
      - p0-stream-tx
  - id: pools-config
    content: 实现 httpx 单例连接池注入与 SQLAlchemy 同步连接池显式配置
    status: pending
  - id: mq-rabbitmq-queue
    content: 新增 aio-pika RabbitMQ 任务队列、多任务路由与 handler 注册架构
    status: pending
  - id: outbox-after-turn
    content: 新增 TaskOutbox 表与 OutboxRelay，将 after_turn 改为同事务入 outbox 并可靠投递
    status: pending
    dependencies:
      - p0-stream-tx
      - mq-rabbitmq-queue
  - id: verify-all
    content: 补齐 P0、信号量、连接池、RabbitMQ、Outbox 测试并运行全量验证
    status: pending
    dependencies:
      - agent-semaphore
      - pools-config
      - outbox-after-turn
---

## 功能概述

在已删除非流式助手接口、仅保留两个 SSE 流式接口（`POST /api/assistant/chat/stream`、`POST /api/assistant/chat/resume/stream`）的基础上，完成流式链路数据库事务治理、并发资源治理，并落地 RabbitMQ 与 Outbox 本地消息表组成的高可靠异步任务基础设施。

## 核心功能

- **P0 流式短事务**：流式对话期间不长期持有数据库 Session 与未提交事务；LLM 等待期间不占数据库连接；用户消息进入图执行前落库，客户端断开不回滚；保持现有回复、确认卡和历史记录行为不变。
- **全局 Agent 并发限制**：可配置 `asyncio.Semaphore` 限制全站同时执行的流式 Agent 请求数；超限时返回可读提示，不无限排队，并与按用户 Redis 频率限流分工。
- **大模型 HTTP 连接池**：为 `ChatOpenAI` 注入单例 `httpx` 客户端，显式配置最大连接数、keepalive 连接数与连接/读取超时，保持 90 秒级流式读取能力。
- **SQLAlchemy 同步连接池**：在现有同步引擎上显式配置 `pool_size`、`max_overflow`、`pool_timeout`、`pool_recycle`，不做 AsyncEngine 迁移。
- **RabbitMQ 异步任务基础设施**：使用 `aio-pika` 搭建 durable topic exchange 与多任务路由，预留方案生成、周报批量、识别、导出等任务类型；本期将助手回合后摘要/长期记忆反思迁移为 `after_turn` 任务。
- **Outbox 本地消息表**：新增 `task_outbox` 表，助手回答落库与待发任务同事务写入，由 OutboxRelay 可靠投递 RabbitMQ；RabbitMQ 未配置或关闭时由 relay 降级执行本地 handler，保证任务不因进程重启或发布失败丢失。
- **验证**：新增 P0 短事务、信号量、连接池、RabbitMQ、Outbox 字段与 relay 相关测试，后端全量测试和前端构建通过。

## 技术栈

- 后端：Python 3.14 + FastAPI + LangGraph + 同步 SQLAlchemy(MySQL) + 现有 `redis>=8.2.1`
- RabbitMQ 客户端：新增 `aio-pika`（`pyproject.toml` 声明依赖）
- HTTP 连接池：`httpx.Client` / `httpx.AsyncClient` 单例注入 `ChatOpenAI`
- 持久化：MySQL 新增 `task_outbox` 表，由现有 `init_db()` 的 `create_all` 自动建表
- 不迁移 AsyncEngine；Redis 继续负责缓存、滑动窗口限流和轻量幂等标记

## 总体方案

将资源按类型分别治理：数据库连接通过短事务按需获取并尽快释放；Agent 并发通过 Semaphore 限流；外部 LLM 网络连接通过单例 httpx 连接池复用；非实时后台任务通过 Outbox + RabbitMQ 解耦，解决“数据库提交成功但消息未发出”的双写不一致问题。

## 一、P0：流式助手短事务与会话生命周期改造

### 1.1 SessionProvider

在 `backend/app/infra/db.py` 增加轻量会话提供者：

- `SessionProvider` 支持两种输入：现有 `Session` 实例（测试兼容，使用 `nullcontext` 包装）或 `Callable[[], ContextManager[Session]]`（生产传 `session_scope`）；
- `open_session(provider)` 统一取得短会话；`session_scope` 保持“成功提交、异常回滚、finally 关闭”语义。

### 1.2 工具层短会话

- `backend/app/tools/assistant.py` 的 `build_assistant_tools(session_or_provider, user_id)` 同时兼容 Session 与 provider；
- `app/tools/*.py` 中各工具不再在构造时长期捕获 Session，而是在工具执行体内 `with open_session(provider) as session:` 获取短会话，查询/写入完成立即提交释放；
- `guard_write`、`run_write` 经 `invoke_tool` 调用原始写工具时同样使用 provider：确认卡弹出前不写库，确认后由写工具短事务提交。

### 1.3 AssistantService 阶段短事务

- `chat_stream` / `resume_stream` 按阶段使用短事务，不跨 `await` 持有 Session；
- `_begin_turn` 拆分：

1. 短会话读取会话行、历史消息、档案、记忆等，转为纯数据上下文（`row_id`、`session_id`、`previous_workflow`、`active_workflow`、`packed_messages` 等，不携带跨会话 ORM 对象）；
2. 关闭会话后执行 `rewrite_packed_user` 等可能调用模型的步骤；
3. 短事务写入用户消息并提交，保证进入图执行前用户消息已落库；

- 图执行期间不持有数据库会话，prefetch 与工具调用各自使用 provider 短会话；
- `interrupt` 分支的 `enrich_interrupt` 使用独立短事务；
- `_finish_turn` 使用独立短事务重新加载会话行，写助手消息、更新时间/标题/工作流字段并在同事务写 Outbox 记录；
- `resume_stream` 的 pending 查询、决策归一化、interrupt 补全、`_finish_turn` 均使用短事务；
- 流式异常、取消或客户端断开时，已提交的用户消息不回滚；未完成的助手回答不会覆盖已提交状态。

### 1.4 路由与膳食方案长事务

- `backend/app/modules/assistant/router.py` 移除包住整个流式生成器的 `with session_scope()`，仅保留流式前 `_ensure_session` 所需的短事务；
- `backend/app/modules/meal_plan/router.py` 将 `/generate`、`/preview` 的跨 `await` 长事务改为阶段短事务：短会话读取档案/冰箱后释放连接，异步生成方案，再按需开短事务保存；`MealPlanService` 对应拆分为短事务读写阶段，接口返回不变。

## 二、全局 Agent 并发信号量

- `backend/app/core/config.py` 新增 `agent_max_concurrency: int = 20`、`agent_acquire_timeout_sec: float = 3.0`；
- 新增 `backend/app/common/concurrency.py`：`AgentConcurrencyLimiter` 按当前事件循环惰性创建 `asyncio.Semaphore`，避免测试多次 `asyncio.run` 的事件循环绑定问题；
- 提供异步上下文 `slot()`：`asyncio.wait_for(semaphore.acquire(), timeout)`，超时返回 busy 信号，退出时 `release()`；
- 两个流式路由在开始消费生成器前获取 slot，整个 SSE 生命周期在 `finally` 释放；
- 超限时直接返回 `error_event("当前咨询人数较多，请稍后再试", code=42900)`，不进入图执行；
- Redis 按用户每分钟限流负责频率控制，Semaphore 负责全站同时执行并发数，两者独立。

## 三、httpx 连接池

- `config.py` 新增：`llm_http_max_connections=100`、`llm_http_max_keepalive_connections=20`、`llm_http_connect_timeout_sec=5.0`、`llm_http_read_timeout_sec=90.0`、`llm_http_pool_timeout_sec=10.0`；
- `backend/app/llm/chat.py` 增加 `@lru_cache` 的 `get_http_client()` / `get_async_http_client()`：
- `httpx.Limits(max_connections=..., max_keepalive_connections=...)`；
- `httpx.Timeout(connect=5, read=90, write=30, pool=10)`；
- `_build` 构造 `ChatOpenAI` 时传入 `http_client`、`http_async_client`，保留 `timeout=90`、`max_retries=1`、`extra_body={"enable_thinking": False}`；
- 保持 `get_chat_model` / `get_vision_model` 的 `@lru_cache` 单例，确保连接池和 TCP 复用；`ChatOllama` 不改。

## 四、SQLAlchemy 同步连接池

- `config.py` 新增 `db_pool_size=20`、`db_max_overflow=10`、`db_pool_timeout=30`、`db_pool_recycle=1800`；
- `app/infra/db.py` 的 `_ensure_engine` 将参数传给 `create_engine`，保留 `pool_pre_ping=True`、`future=True`；
- 测试自建 SQLite 引擎不受影响；本次不做 AsyncEngine 迁移。

## 五、RabbitMQ 任务队列（aio-pika）

### 5.1 配置

- `rabbitmq_url: str = ""`（空字符串表示未启用，自动降级）
- `mq_enabled: bool = True`
- `mq_exchange_name: str = "ssj.tasks"`（durable topic exchange）
- `mq_retry_max: int = 3`、`mq_retry_delay_ms: int = 5000`
- `mq_worker_prefetch: int = 4`、`mq_worker_concurrency: int = 4`
- 预留 routing key 常量：`task.after_turn`、`task.meal_plan`、`task.weekly_report`、`task.recognition`、`task.export`

### 5.2 `backend/app/infra/task_queue.py`

- 使用 `aio_pika.connect_robust` 惰性连接；发布启用 publisher confirm 与 persistent delivery；
- 消息 envelope：`{task_id, task_type, retry, created_at, payload}`，JSON 序列化；
- 提供 `publish_task(task_type, payload, task_id) -> bool`：未配置、关闭或连接/发布失败时返回 False，不抛异常阻断主流程；
- 声明 durable topic exchange、durable 工作队列、按 routing key 绑定；配置 retry 队列（TTL 延迟回主队列）与死信队列 `ssj.dead_letter`；
- worker 使用手动 ACK；handler 成功后 ACK 原消息；失败时按 retry 计数投递 retry queue 延迟重试，超过 `mq_retry_max` 投递 DLQ 后 ACK 原消息；异常不阻塞其他消息；
- `register_task_handler(task_type, handler)` 注册表支持多任务扩展；本期注册 `after_turn`，其他任务类型只预留常量和扩展点；
- worker 提供启动/优雅停止接口，由 `main.py` lifespan 启动与关闭；连接失败仅告警、不阻断应用启动。

## 六、Outbox 本地消息表（本期实现）

### 6.1 表结构

在 `backend/app/infra/tables.py` 新增 `TaskOutbox(AuditMixin, Base)`，表名 `task_outbox`：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | Integer PK autoincrement | 主键 |
| task_id | String(36) unique index not null | 任务唯一 ID（UUID4），消息 envelope 与消费幂等键 |
| task_type | String(40) index not null | 任务类型，如 after_turn / meal_plan / weekly_report / recognition / export |
| payload_json | MEDIUMTEXT（mysql）/ Text | 任务参数 JSON |
| status | String(16) not null default pending | pending / sending / sent / failed |
| attempts | Integer not null default 0 | 投递尝试次数 |
| next_retry_at | DateTime nullable | 下次可投递时间（退避调度） |
| locked_until | DateTime nullable | sending 状态租约过期时间，用于 relay 崩溃恢复 |
| last_error | String(500) default "" | 最近一次失败原因 |
| sent_at | DateTime nullable | 成功投递或降级本地执行成功时间 |
| AuditMixin 字段 | - | created_at / updated_at / created_by / updated_by / is_deleted / deleted_at |


索引：`task_id` 唯一索引；复合索引 `(status, next_retry_at, id)` 供 relay 拉取待投递任务；`task_type` 索引。

### 6.2 同事务写入

- 在 `_finish_turn` 的独立短事务中，将“新增 assistant 消息、更新会话标题/工作流字段、插入 `task_outbox`（task_type=`after_turn`、task_id=uuid、payload_json 含 user_id/session_id/message/answer/intent）”放在同一事务提交；
- 仅当 RabbitMQ 已配置且 `mq_enabled=True` 时写入 outbox 走 MQ；若未配置或关闭，仍写入 outbox 由 relay 本地降级执行，保持逻辑统一；
- `_schedule_after_turn` 不再直接 `asyncio.create_task` 或直接 `enqueue_task`，改为提交后唤醒 relay（通过进程内 `asyncio.Event`），定时轮询作为兜底。

### 6.3 OutboxRelay

新增 `backend/app/infra/outbox.py`，在 `main.py` lifespan 启动/优雅停止：

1. 轮询条件：`status='pending' AND (next_retry_at IS NULL OR next_retry_at <= now) AND is_deleted=0`，按 `id` 排序取 `outbox_batch_size`（默认 20），间隔 `outbox_poll_interval_sec`（默认 1.0 秒），支持事件唤醒；
2. 认领：短事务将命中行更新为 `status='sending'`、`locked_until=now+lease`、`attempts += 1` 并提交；MySQL 使用 `SELECT ... FOR UPDATE SKIP LOCKED` 避免多实例重复认领，SQLite 测试环境降级为普通查询；
3. 投递（不在数据库事务中，避免长事务）：RabbitMQ 可用时调用 `publish_task`（publisher confirm 成功才算成功）；RabbitMQ 未配置/关闭时直接调用已注册 handler 的本地降级执行（`after_turn` 使用 `asyncio.to_thread(run_after_turn, ...)`），受 worker 并发限制；
4. 结果回写（独立短事务）：成功则 `status='sent'`、`sent_at=now`；失败则保留 `last_error`、`attempts` 已在认领时累计，未超 `outbox_max_attempts`（默认 10）则 `status='pending'` 并按指数退避设置 `next_retry_at`，超过则 `status='failed'` 并记告警日志；
5. 恢复与清理：定时将 `status='sending'` 且 `locked_until < now` 的行重置为 pending（或按 attempts 判定 failed），防止 relay 崩溃卡死；定期软删 `sent`/`failed` 且超过 `outbox_retention_days`（默认 7 天）的记录，控制表体积。

### 6.4 RabbitMQ 侧可靠性与幂等

- Outbox 保证“DB 提交后任务必留痕”，RabbitMQ 侧用 durable exchange/queue、持久化消息、publisher confirm、消费者手动 ACK、retry queue TTL 延迟重投、超限进入 DLQ，形成端到端至少一次投递；
- 消费端执行 `after_turn` 前用 Redis `SET NX` 检查 `mq:done:{task_id}`（TTL 24 小时）防重复执行；Redis 不可用时依赖 `run_after_turn` 的业务幂等（摘要游标、记忆重复校验）并记录日志；
- worker 执行 `run_after_turn` 时使用独立 `session_scope` 短事务，不依赖请求期 Session；任务失败不影响用户已收到的回答。

### 6.5 配置项

- `outbox_poll_interval_sec: float = 1.0`
- `outbox_batch_size: int = 20`
- `outbox_max_attempts: int = 10`
- `outbox_retry_base_sec: float = 5.0`
- `outbox_retention_days: int = 7`
- `outbox_lease_sec: int = 120`

## 七、功能 MQ 接入边界

| 功能 | 是否接 MQ | 结论 |
| --- | --- | --- |
| 助手回合后摘要/长期记忆反思 | 本期接入 | 非实时、含 LLM 调用；Outbox + RabbitMQ `task.after_turn` |
| 膳食方案生成/预览/换菜 | 后续可接 | 需前端任务轮询与草稿恢复；本期仅修跨 await 长事务，预留 `task.meal_plan` |
| 周报批量 | 后续可接 | 预留 `task.weekly_report`；当前单次周报保持同步 |
| 识别/导出 | 后续可接 | 预留 `task.recognition`、`task.export`，本期不改即时识别接口 |
| 营养周报单次、知识问答、流式菜谱/吃什么呢/烹饪助手、核心对话与确认卡、使用记录写入 | 不接 | 实时/短请求/依赖 SSE 与 LangGraph HITL checkpoint |


## 目录结构

```
backend/
├── main.py                                  # [MODIFY] lifespan 启动/停止 RabbitMQ worker 与 OutboxRelay（失败只告警）
├── pyproject.toml                           # [MODIFY] 增加 aio-pika 依赖并确认 httpx 声明
├── app/
│   ├── common/
│   │   └── concurrency.py                   # [NEW] AgentConcurrencyLimiter：按事件循环惰性创建 Semaphore，slot() 超时与释放
│   ├── core/
│   │   └── config.py                        # [MODIFY] 新增并发、httpx、SQLAlchemy 连接池、RabbitMQ、Outbox 配置项
│   ├── infra/
│   │   ├── db.py                            # [MODIFY] SessionProvider/open_session；create_engine 显式配置连接池参数
│   │   ├── tables.py                        # [MODIFY] 新增 TaskOutbox 表字段、索引与审计字段
│   │   ├── task_queue.py                    # [NEW] aio-pika RabbitMQ：发布/消费/手动 ACK/retry queue/DLQ/handler 注册/降级
│   │   └── outbox.py                        # [NEW] Outbox 写入工具与 OutboxRelay：认领、发布/本地降级、退避、恢复、清理
│   ├── llm/
│   │   └── chat.py                          # [MODIFY] 单例 httpx Client/AsyncClient 注入 ChatOpenAI，配置 Limits 与分层超时
│   ├── tools/
│   │   ├── assistant.py                     # [MODIFY] build_assistant_tools 支持 Session 或 SessionProvider
│   │   ├── fridge.py                        # [MODIFY] 工具内部通过 open_session(provider) 使用短会话
│   │   ├── meals.py                         # [MODIFY] 同上
│   │   ├── profile.py                       # [MODIFY] 同上
│   │   ├── nutrition.py                     # [MODIFY] 同上
│   │   ├── meal_plan.py                     # [MODIFY] 同上
│   │   ├── kitchen.py                       # [MODIFY] 按需适配 provider 短会话
│   │   ├── guide.py                         # [MODIFY] 按需适配 provider 短会话
│   │   ├── shiyun.py                        # [MODIFY] 按需适配 provider 短会话
│   │   └── memory.py                        # [MODIFY] 按需适配 provider 短会话
│   └── modules/
│       ├── assistant/
│       │   ├── router.py                    # [MODIFY] 移除流式外层 session_scope；接入 Semaphore slot、busy 错误事件与 finally 释放
│       │   └── service.py                   # [MODIFY] chat_stream/resume_stream 阶段短事务；_finish_turn 同事务写 Outbox；worker 执行 run_after_turn
│       ├── meal_plan/
│       │   ├── router.py                    # [MODIFY] generate/preview 跨 await 长事务改阶段短事务
│       │   └── service.py                   # [MODIFY] 拆开档案/冰箱读取、LLM 生成与落库阶段的短会话
│       └── (其他模块不改业务逻辑)
└── tests/
    ├── test_assistant_hitl.py               # [MODIFY] 适配流式短事务，补断连不丢用户消息、resume 短事务测试
    ├── test_assistant_write.py              # [MODIFY] 验证工具短会话与确认后提交不回归
    ├── test_assistant_memory.py             # [MODIFY] 适配短会话与 Outbox/线程降级调度
    └── test_concurrency_and_pools.py        # [NEW] 覆盖信号量、httpx 配置、SQLAlchemy 连接池、RabbitMQ 队列与 Outbox relay/字段/幂等测试
```

## 验证策略

- P0：用可追踪打开/关闭次数的假 provider 验证流式等待期间无长会话；验证 `_begin_turn` 后用户消息已提交；模拟 `GeneratorExit` 后用户消息仍在；覆盖 `resume_stream` 与 `meal_plan` 路由短事务。
- 信号量：低并发配置下并发请求不超过上限；等待超时返回 42900；结束后释放 slot；跨事件循环可创建。
- 连接池：断言 `ChatOpenAI` 注入的 httpx Limits/超时与配置一致且保持单例；断言 `_ensure_engine` 连接池参数生效。
- Outbox 与 RabbitMQ：验证 `task_outbox` 表字段/索引存在；验证 `_finish_turn` 在同一事务写入 assistant 消息与 Outbox；fake publisher/handler 覆盖认领、发布成功标 sent、失败退避重试、超限 failed、sending 租约恢复、本地降级执行、清理旧记录、task_id 幂等与多任务路由常量/handler 注册；不依赖真实 RabbitMQ 服务。
- 全量回归：后端 `pytest`（当前 169 项 + 新增全部通过）、前端 `npm run build` 通过。