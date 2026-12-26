---
name: assistant-p0-and-resource-pools
overview: 保留 P0 短事务、并发信号量、httpx/SQLAlchemy 连接池、RabbitMQ 任务队列与 Outbox 的既定计划；按用户要求精简 task_outbox 字段：去掉与 routing_key 重复的 task_type，统一用 routing_key 作为任务路由/类型，保留满足消息 ID、内容、交换机、路由 key、发送时间、签收状态与重试所需的最小字段集。
todos:
  - id: p0-session-provider
    content: 新增 SessionProvider 与 open_session，并改造 tools 层按次短会话
    status: pending
  - id: p0-stream-tx
    content: 重构助手流式短事务并移除路由外层长会话，修复 meal_plan 跨 await 长事务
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
    content: 新增 aio-pika RabbitMQ 任务队列、routing key 路由与 handler 注册
    status: pending
  - id: outbox-after-turn
    content: 新增精简字段 TaskOutbox 与 OutboxRelay，after_turn 同事务入 outbox 并可靠投递
    status: pending
    dependencies:
      - p0-stream-tx
      - mq-rabbitmq-queue
  - id: verify-all
    content: 补齐 P0、信号量、连接池、RabbitMQ、Outbox 单测并运行全量验证
    status: pending
    dependencies:
      - agent-semaphore
      - pools-config
      - outbox-after-turn
---

## 需求概述
在已删除非流式助手接口、仅保留 `chat/stream` 与 `chat/resume/stream` 两个 SSE 接口的基础上，完成助手链路的数据库事务治理、并发资源治理，并落地 RabbitMQ + Outbox 异步任务体系。

## 核心功能
- **P0 流式短事务**：流式对话期间不长期持有数据库 Session 与未提交事务；LLM 等待期间不占用数据库连接；用户消息进入图执行前提交，客户端断开不回滚；现有回复、确认卡和历史记录行为不变。
- **全局 Agent 并发限制**：用可配置 `asyncio.Semaphore` 限制全站同时执行的流式 Agent 请求数；超限返回可读提示，不无限排队；与 Redis 按用户频率限流区分职责。
- **HTTP 连接池**：为 `ChatOpenAI` 注入单例 `httpx` 客户端，显式配置最大连接数、keepalive 与分层超时，保留 90 秒级流式读取能力。
- **数据库连接池**：在现有同步 SQLAlchemy 引擎显式配置 `pool_size`、`max_overflow`、`pool_timeout`、`pool_recycle`，不做 AsyncEngine 迁移。
- **RabbitMQ 异步任务基础设施**：基于 `aio-pika` 搭建 durable topic exchange 与多任务路由，预留方案生成、周报批量、识别、导出等任务类型；本期迁移助手回合后摘要与长期记忆反思为 `after_turn` 任务。
- **Outbox 本地消息表**：新增精简的 `task_outbox` 表；助手回答落库与待发任务同事务写入，由 `OutboxRelay` 可靠投递 RabbitMQ；RabbitMQ 未配置或关闭时由 relay 降级执行本地 handler，保证数据库提交后的任务不丢失。
- **验证**：新增 P0、信号量、连接池、RabbitMQ、Outbox 测试，后端全量测试与前端构建通过。


## 技术栈
- Python 3.14 + FastAPI + LangGraph + 同步 SQLAlchemy(MySQL) + 现有 `redis>=8.2.1`
- RabbitMQ 客户端新增 `aio-pika`（`pyproject.toml` 声明）
- HTTP 连接池：`httpx.Client` / `httpx.AsyncClient` 单例注入 `ChatOpenAI`
- 不迁移 AsyncEngine；Redis 继续负责缓存、滑动窗口限流与轻量幂等标记

## 总体方案
按资源类型分别治理：数据库连接通过短事务按需获取并尽快释放；Agent 并发由全局 `asyncio.Semaphore` 限制；外部 LLM 网络连接由单例 `httpx` 连接池复用；非实时后台任务通过 Outbox + RabbitMQ 解耦，解决“数据库提交成功但消息未发出”的双写不一致。

## 一、P0：流式助手短事务与会话生命周期改造
- `backend/app/infra/db.py` 新增 `SessionProvider` 与 `open_session(provider)`：兼容现有 `Session`（测试用 `nullcontext`）或可调用上下文管理器（生产传 `session_scope`），短会话保持成功提交、异常回滚、finally 关闭。
- `backend/app/tools/assistant.py` 的 `build_assistant_tools(session_or_provider, user_id)` 兼容 Session 与 provider；`backend/app/tools/*.py`（fridge、meals、profile、nutrition、meal_plan、kitchen、guide、shiyun、memory）改为在工具执行体内 `with open_session(provider) as session:` 使用短会话，执行完立即释放；`guard_write`、`run_write`、`invoke_tool` 同步适配，确认前不落库。
- `backend/app/modules/assistant/service.py`：
  - `chat_stream` / `resume_stream` 按阶段使用短事务，不跨 `await` 持有 Session；
  - `_begin_turn` 拆分：短会话读取会话、历史、档案、记忆并转为纯数据上下文（`row_id`、`session_id`、previous/active workflow、`packed_messages` 等，不返回跨会话 ORM 对象）→ 关闭会话后执行 `rewrite_packed_user` → 短事务写入用户消息并提交；
  - 图执行期间 prefetch 与工具各自使用 provider 短会话；`interrupt` 的 `enrich_interrupt` 使用独立短事务；
  - `_finish_turn` 使用独立短事务重新加载会话行，写助手消息、标题、工作流字段，并在**同一事务**写 Outbox 记录；
  - `resume_stream` 的 pending 查询、决策归一化、interrupt 补全、`_finish_turn` 均使用短事务。
- `backend/app/modules/assistant/router.py` 移除包住流式生成器的 `with session_scope()`，只保留流式前 `_ensure_session` 短事务。
- `backend/app/modules/meal_plan/router.py` 与 `service.py` 修复 `/generate`、`/preview` 跨 `await` 长事务：短会话读取档案/冰箱后释放，异步生成方案，再按需短事务保存；接口返回不变。

## 二、全局 Agent 并发信号量
- `backend/app/core/config.py` 新增 `agent_max_concurrency: int = 20`、`agent_acquire_timeout_sec: float = 3.0`。
- 新增 `backend/app/common/concurrency.py`：`AgentConcurrencyLimiter` 按当前事件循环惰性创建 `asyncio.Semaphore`；异步上下文 `slot()` 使用 `asyncio.wait_for(acquire(), timeout)`，超时返回 busy，退出释放。
- 两个流式路由在消费生成器前获取 slot，整个 SSE 生命周期在 `finally` 释放；超限返回 `error_event("当前咨询人数较多，请稍后再试", code=42900)`。

## 三、httpx 连接池
- `config.py` 新增：`llm_http_max_connections=100`、`llm_http_max_keepalive_connections=20`、`llm_http_connect_timeout_sec=5.0`、`llm_http_read_timeout_sec=90.0`、`llm_http_pool_timeout_sec=10.0`。
- `backend/app/llm/chat.py` 新增 `@lru_cache` 的 `get_http_client()` / `get_async_http_client()`，使用 `httpx.Limits` 与 `httpx.Timeout(connect=5, read=90, write=30, pool=10)`；`_build` 注入 `ChatOpenAI(http_client=..., http_async_client=...)`，保留 `timeout=90`、`max_retries=1`、`extra_body={"enable_thinking": False}`，保持模型 `@lru_cache` 单例；`ChatOllama` 不改。

## 四、SQLAlchemy 同步连接池
- `config.py` 新增 `db_pool_size=20`、`db_max_overflow=10`、`db_pool_timeout=30`、`db_pool_recycle=1800`。
- `backend/app/infra/db.py` 的 `_ensure_engine` 将这些参数传入 `create_engine`，保留 `pool_pre_ping=True`、`future=True`；测试自建 SQLite 引擎不受影响。

## 五、RabbitMQ 任务队列（aio-pika）
### 配置
- `rabbitmq_url: str = ""`（为空视为未启用，自动降级）
- `mq_enabled: bool = True`
- `mq_exchange_name: str = "ssj.tasks"`（durable topic exchange）
- `mq_retry_max: int = 3`、`mq_retry_delay_ms: int = 5000`
- `mq_worker_prefetch: int = 4`、`mq_worker_concurrency: int = 4`
- 路由 key 常量：`task.after_turn`、`task.meal_plan`、`task.weekly_report`、`task.recognition`、`task.export`

### `backend/app/infra/task_queue.py`
- 使用 `aio_pika.connect_robust` 惰性连接；发布启用 publisher confirm 与 persistent delivery。
- 消息 envelope：`{task_id, routing_key, retry, created_at, payload}`（`routing_key` 同时代表任务类型，不单独设 `task_type`）。
- `publish_task(routing_key, payload, task_id) -> bool`：未配置、关闭或连接/发布失败返回 False，不阻断主流程。
- 声明 durable topic exchange、durable 工作队列、retry queue（TTL 延迟回主队列）与 DLQ `ssj.dead_letter`。
- worker 手动 ACK；handler 成功后 ACK；失败按 retry 计数投递 retry queue 延迟重试，超过 `mq_retry_max` 投递 DLQ 后 ACK 原消息。
- `register_task_handler(routing_key, handler)` 注册表按 routing key 分发，支持多任务扩展；本期注册 `task.after_turn`，其他类型只预留常量与扩展点。
- worker 启停接口由 `main.py` lifespan 启动与关闭；连接失败仅告警、不阻断应用启动。

## 六、Outbox 本地消息表（本期实现，精简字段）
### 表结构
在 `backend/app/infra/tables.py` 新增 `TaskOutbox(AuditMixin, Base)`，表名 `task_outbox`。已删除重复字段：不设 `task_type`（由 `routing_key` 统一承担路由与 handler 分发），不设 `locked_until`（租约恢复复用 `AuditMixin.updated_at`）。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | Integer PK autoincrement | 主键，relay 分批排序用 |
| task_id | String(36) unique index not null | 消息 ID（UUID4），消息 envelope 与消费幂等键 |
| exchange_name | String(100) not null default "" | 交换机名称，实际发布使用的 RabbitMQ exchange |
| routing_key | String(100) not null default "" | 消息路由 key 兼任务类型，如 `task.after_turn` |
| payload_json | MEDIUMTEXT（mysql）/ Text not null default "{}" | 消息内容 JSON（after_turn 含 user_id/session_id/message/answer/intent） |
| status | String(16) not null default "pending" | 投递/签收状态：pending、sending、sent、failed、acked |
| attempts | Integer not null default 0 | relay 投递尝试次数 |
| next_retry_at | DateTime nullable | 下次可投递时间，指数退避调度 |
| last_error | String(500) default "" | 最近一次投递失败原因 |
| sent_at | DateTime nullable | 发送成功时间（publisher confirm 成功），与 created_at/updated_at 语义不同 |
| acked_at | DateTime nullable | 消费端处理成功并 ACK 的签收时间 |
| AuditMixin | created_at/updated_at/created_by/updated_by/is_deleted/deleted_at | 项目统一审计字段，其中 updated_at 用于 sending 租约恢复 |

索引：`task_id` 唯一索引；复合索引 `(status, next_retry_at, id)` 供 relay 拉取待投递任务；`routing_key` 可加普通索引便于按任务类型排查（不再设 `task_type` 索引）。

### 同事务写入
- `_finish_turn` 的独立短事务中，将“新增 assistant 消息、更新会话标题/工作流字段、插入 `task_outbox`（task_id=uuid、exchange_name=settings.mq_exchange_name、routing_key=ROUTING_AFTER_TURN、payload_json）”放在同一事务提交。
- 即使 RabbitMQ 未配置或关闭也写入 outbox，由 relay 本地降级执行 after_turn handler，保持逻辑统一。
- `_schedule_after_turn` 不再直接 `asyncio.create_task` 或直接发布，改为提交后通过进程内 `asyncio.Event` 唤醒 relay，定时轮询作为兜底。

### OutboxRelay
新增 `backend/app/infra/outbox.py`，在 `main.py` lifespan 启动与优雅停止：
1. 轮询条件：`status='pending' AND (next_retry_at IS NULL OR next_retry_at <= now) AND is_deleted=0`，按 id 排序取 `outbox_batch_size`（默认 20），间隔 `outbox_poll_interval_sec`（默认 1.0 秒），支持事件唤醒；先恢复过期的 sending 行。
2. 认领：短事务将命中行更新为 `status='sending'`、`attempts+=1`（`updated_at` 自动刷新）并提交；MySQL 使用 `SELECT ... FOR UPDATE SKIP LOCKED`，SQLite 测试降级普通查询。
3. 投递（不在数据库事务中）：RabbitMQ 可用时调用 `publish_task(routing_key, payload, task_id)`，publisher confirm 成功才算成功；RabbitMQ 未配置或关闭时调用已注册 handler 本地降级执行（`after_turn` 用 `asyncio.to_thread(run_after_turn, ...)`），受 worker 并发限制。
4. 结果回写（独立短事务）：成功写 `status='sent'`、`sent_at=now`（本地降级也标 sent）；失败记录 `last_error`，未超 `outbox_max_attempts`（默认 10）则 `status='pending'` 并按指数退避设置 `next_retry_at`，超过则 `status='failed'` 并告警日志。
5. 恢复与清理：定时将 `status='sending'` 且 `updated_at < now - outbox_lease_sec` 的行重置为 pending（attempts 超限则 failed）；定期软删 `sent/failed` 且超过 `outbox_retention_days`（默认 7 天）的记录。
6. 消费端 ack 追踪：RabbitMQ worker 业务 handler 成功后，best-effort 用独立短事务按 `task_id` 更新 outbox 为 `status='acked'`、`acked_at=now`；更新失败不影响业务。消费幂等用 Redis `SETNX mq:done:{task_id}`（TTL 24 小时），Redis 不可用依赖业务幂等。

### 新增 Outbox 配置
`outbox_poll_interval_sec=1.0`、`outbox_batch_size=20`、`outbox_max_attempts=10`、`outbox_retry_base_sec=5.0`、`outbox_retention_days=7`、`outbox_lease_sec=120`。

## 七、功能 MQ 接入边界
| 功能 | 是否接 MQ | 结论 |
| --- | --- | --- |
| 助手回合后摘要/长期记忆反思 | 本期接入 | 非实时、含 LLM 调用；Outbox + RabbitMQ `task.after_turn` |
| 膳食方案生成/预览/换菜 | 后续可接 | 需前端任务轮询与草稿恢复；本期只修跨 await 长事务，预留 `task.meal_plan` |
| 周报批量 | 后续可接 | 预留 `task.weekly_report`；当前单次周报保持同步 |
| 识别/导出 | 后续可接 | 预留 `task.recognition`、`task.export`，本期不改即时识别接口 |
| 营养周报单次、知识问答、流式菜谱/吃什么呢/烹饪助手、核心对话与确认卡、使用记录写入 | 不接 | 实时/短请求/依赖 SSE 与 LangGraph HITL checkpoint |

## 目录结构
```
backend/
├── main.py                                  # [MODIFY] lifespan 启动/停止 RabbitMQ worker 与 OutboxRelay
├── pyproject.toml                           # [MODIFY] 增加 aio-pika 依赖并确认 httpx 声明
├── app/
│   ├── common/concurrency.py               # [NEW] AgentConcurrencyLimiter
│   ├── core/config.py                      # [MODIFY] 并发、httpx、SQLAlchemy 连接池、RabbitMQ、Outbox 配置
│   ├── infra/
│   │   ├── db.py                           # [MODIFY] SessionProvider/open_session；create_engine 连接池参数
│   │   ├── tables.py                       # [MODIFY] 新增 TaskOutbox 模型（精简字段）
│   │   ├── task_queue.py                   # [NEW] aio-pika 发布/消费/ACK/retry/DLQ/handler 注册/降级
│   │   └── outbox.py                       # [NEW] Outbox 写入工具与 OutboxRelay
│   ├── llm/chat.py                         # [MODIFY] 单例 httpx 客户端注入 ChatOpenAI
│   ├── tools/                              # [MODIFY] assistant.py 及 fridge/meals/profile/nutrition/meal_plan/kitchen/guide/shiyun/memory 按次短会话
│   └── modules/
│       ├── assistant/{router.py,service.py} # [MODIFY] 短事务、信号量、_finish_turn 同事务写 Outbox
│       └── meal_plan/{router.py,service.py} # [MODIFY] 跨 await 长事务改阶段短事务
└── tests/
    ├── test_assistant_hitl.py              # [MODIFY] 适配短事务、断连不丢用户消息
    ├── test_assistant_write.py             # [MODIFY] 工具短会话与确认后提交不回归
    ├── test_assistant_memory.py            # [MODIFY] 短会话与 Outbox 降级调度
    └── test_concurrency_and_pools.py       # [NEW] 信号量、httpx、连接池、RabbitMQ、Outbox 测试
```

## 性能与可靠性说明
- 大模型等待期间不持有数据库连接；Semaphore 防并发雪崩；httpx 单例复用 TCP。
- Outbox 保证 DB 提交后任务必留痕；RabbitMQ 使用 durable exchange/queue、持久化消息、publisher confirm、手动 ACK、retry queue、DLQ 形成至少一次投递；消费端按 task_id 幂等；`sent_at`/`acked_at` 与 AuditMixin 时间区分语义。
- 本地无 RabbitMQ 时 outbox relay 降级执行本地 handler；单元测试不依赖真实 broker。

## 验证策略
- P0：假 provider 追踪会话打开/关闭，验证 LLM 流式等待期间无长会话；验证 `_begin_turn` 后用户消息已提交；模拟 `GeneratorExit` 后消息仍在；覆盖 `resume_stream` 与 `meal_plan` 短事务。
- 信号量：低并发配置下并发请求不超上限；超时返回 42900；结束后释放；跨事件循环可创建。
- 连接池：断言 `ChatOpenAI` 注入 httpx Limits/超时与配置一致且单例；断言 `_ensure_engine` 连接池参数生效。
- Outbox/RabbitMQ：验证字段/索引；验证 `_finish_turn` 同事务写 assistant 消息与 Outbox；fake publisher/handler 覆盖认领、sent、失败退避、超限 failed、sending 按 updated_at 恢复、本地降级、acked 回写、清理、幂等与多任务 handler 注册；不依赖真实 broker。
- 全量回归：后端 `pytest`（169 项 + 新增全部通过）、前端 `npm run build` 通过。

