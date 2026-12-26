---
name: assistant-p0-and-resource-pools
overview: 在既定 P0 短事务、并发信号量、httpx/SQLAlchemy 连接池、RabbitMQ 与 Outbox 计划上，补齐 Outbox 消息状态巡检与兜底能力：定时扫描待投递/发送中/已发送未签收任务重发或转失败，提供失败任务人工重试手段，并定时清理已完成消费记录。
todos:
  - id: p0-session-provider
    content: 新增 SessionProvider 与 open_session，并改造 tools 层为按次短会话
    status: pending
  - id: p0-stream-tx
    content: 重构助手流式短事务并移除路由外层长会话，修复 meal_plan 跨 await 长事务
    status: pending
    dependencies:
      - p0-session-provider
  - id: agent-semaphore
    content: 实现 AgentConcurrencyLimiter 并接入两个流式路由的并发限制与忙时提示
    status: pending
    dependencies:
      - p0-stream-tx
  - id: pools-config
    content: 配置 httpx 单例连接池注入 ChatOpenAI 与 SQLAlchemy 同步连接池参数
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
  - id: outbox-monitor-retry-cleanup
    content: 补充 OutboxRelay 超时未签收重发、租约恢复、DLQ 失败回写、人工重试脚本与已完成消息清理
    status: pending
    dependencies:
      - outbox-after-turn
  - id: verify-all
    content: 补齐 P0、信号量、连接池、RabbitMQ、Outbox 巡检重试清理测试并运行全量验证
    status: pending
    dependencies:
      - agent-semaphore
      - pools-config
      - outbox-monitor-retry-cleanup
---

## 用户需求

在已删除非流式助手接口、仅保留两个 SSE 流式接口的基础上，完成并发与资源治理改造，并确保异步任务“不丢失、可监控、可重试、可清理”。

## 核心功能

- **P0 流式短事务**：流式对话期间不长期持有数据库 Session 与未提交事务；LLM 等待期间不占用数据库连接；用户消息进入图执行前提交，客户端断开不回滚。
- **全局 Agent 并发限制**：通过可配置 `asyncio.Semaphore` 限制全站同时执行的流式 Agent 请求数，超限返回可读提示，不无限排队。
- **HTTP 连接池**：为 `ChatOpenAI` 注入单例 `httpx` 客户端，显式配置最大连接数、keepalive 与分层超时，保留 90 秒级流式读取能力。
- **数据库连接池**：在同步 SQLAlchemy 引擎上显式配置 `pool_size`、`max_overflow`、`pool_timeout`、`pool_recycle`，不做 AsyncEngine 全量迁移。
- **RabbitMQ 多任务队列**：使用 `aio-pika` 搭建 durable topic exchange 与多任务路由，预留方案生成、周报批量、识别、导出等任务类型；本期迁移助手回合后摘要与长期记忆反思。
- **Outbox 本地消息表**：回答落库与待发任务同事务写入，由 OutboxRelay 可靠投递 RabbitMQ，解决数据库提交与消息发送双写不一致。
- **Outbox 状态巡检与兜底**：定时扫描待投递、投递中卡死、已发送但超时未签收及消费失败消息，自动重发或转为失败等待人工处理；提供失败任务人工重试脚本；定时清理已完成消费的旧记录。
- **验证**：补齐 P0、信号量、连接池、RabbitMQ、Outbox 巡检/重试/清理相关测试，后端全量测试与前端构建通过。

## 技术栈

- 后端：Python 3.14 + FastAPI + LangGraph + 同步 SQLAlchemy（MySQL）+ 现有 `redis>=8.2.1`
- RabbitMQ 客户端：新增 `aio-pika`
- HTTP 连接池：`httpx.Client` / `httpx.AsyncClient` 单例注入 `ChatOpenAI`
- 持久化：新增 `task_outbox` 表，由 `init_db()` 的 `create_all` 自动建表
- 不迁移 AsyncEngine；Redis 负责缓存、滑动窗口限流与轻量幂等标记

## 总体方案

将四类资源分别治理：数据库连接通过短事务按需获取并尽快释放；Agent 并发由全局信号量限制；外部 LLM 网络连接由单例 httpx 连接池复用；非实时后台任务通过 Outbox + RabbitMQ 解耦与可靠投递。OutboxRelay 同时承担“投递 + 状态巡检 + 超时重发 + 过期恢复 + 清理”职责，失败任务通过人工重试脚本重新进入自动投递流程。

## 一、P0 流式助手短事务与会话生命周期改造

- `app/infra/db.py` 新增 `SessionProvider` 与 `open_session(provider)`：兼容现有 `Session`（测试使用 `nullcontext`）或可调用上下文管理器（生产传 `session_scope`）；短会话保持成功提交、异常回滚、finally 关闭。
- `app/tools/assistant.py` 的 `build_assistant_tools(session_or_provider, user_id)` 兼容 Session 与 provider；`tools/*.py`（fridge、meals、profile、nutrition、meal_plan、kitchen、guide、shiyun、memory）改为在工具执行体内通过 `with open_session(provider) as session:` 获取短会话，执行完立即释放；`guard_write`、`run_write`、`invoke_tool` 同步适配，确认前不落库。
- `AssistantService`：
- `chat_stream` / `resume_stream` 按阶段使用短事务，不跨 `await` 持有 Session；
- `_begin_turn` 拆分为：短会话读取会话、历史、档案、记忆并转纯数据上下文；关闭会话后执行 `rewrite_packed_user`；短事务写入用户消息并提交；
- 图执行期间 prefetch 与工具各自使用 provider 短会话；`interrupt` 的 `enrich_interrupt` 使用独立短事务；
- `_finish_turn` 使用独立短事务重新加载会话行，写助手消息、标题、工作流字段，并在同一事务插入 `task_outbox` 记录；
- `resume_stream` 的 pending 查询、决策归一化、interrupt 补全、`_finish_turn` 均使用短事务。
- `assistant/router.py` 移除包住流式生成器的 `with session_scope()`，仅保留流式前 `_ensure_session` 短事务。
- `meal_plan/router.py` 与 `service.py` 修复 `/generate`、`/preview` 跨 `await` 的长事务：短会话读取档案/冰箱后释放，异步生成方案，再按需短事务保存；接口返回不变。

## 二、全局 Agent 并发信号量

- `config.py` 新增 `agent_max_concurrency: int = 20`、`agent_acquire_timeout_sec: float = 3.0`。
- 新增 `app/common/concurrency.py`：`AgentConcurrencyLimiter` 按当前事件循环惰性创建 `asyncio.Semaphore`；异步上下文 `slot()` 使用 `asyncio.wait_for(acquire(), timeout)`，超时返回 busy，退出释放。
- 两个流式路由在消费生成器前获取 slot，整个 SSE 生命周期在 `finally` 释放；超限返回 `error_event("当前咨询人数较多，请稍后再试", code=42900)`。

## 三、httpx 与 SQLAlchemy 连接池

- httpx 配置：`llm_http_max_connections=100`、`llm_http_max_keepalive_connections=20`、`llm_http_connect_timeout_sec=5.0`、`llm_http_read_timeout_sec=90.0`、`llm_http_pool_timeout_sec=10.0`。
- `app/llm/chat.py` 新增 `@lru_cache` 单例 `get_http_client()` / `get_async_http_client()`，使用 `httpx.Limits` 与 `httpx.Timeout(connect=5, read=90, write=30, pool=10)`；`ChatOpenAI` 注入 `http_client`、`http_async_client`，保留 `timeout=90`、`max_retries=1`、`enable_thinking=False`、模型 `@lru_cache` 单例；`ChatOllama` 不改。
- SQLAlchemy 配置：`db_pool_size=20`、`db_max_overflow=10`、`db_pool_timeout=30`、`db_pool_recycle=1800`；`_ensure_engine` 将这些参数传入 `create_engine`，保留 `pool_pre_ping=True`、`future=True`；测试自建 SQLite 不受影响。

## 四、RabbitMQ 任务队列（aio-pika）

- 配置：`rabbitmq_url: str = ""`（为空视为未启用、自动降级）、`mq_enabled: bool = True`、`mq_exchange_name: str = "ssj.tasks"`、`mq_retry_max: int = 3`、`mq_retry_delay_ms: int = 5000`、`mq_worker_prefetch: int = 4`、`mq_worker_concurrency: int = 4`。
- 路由 key 常量：`task.after_turn`、`task.meal_plan`、`task.weekly_report`、`task.recognition`、`task.export`；routing key 同时代表任务类型，不单独设置 task_type。
- `app/infra/task_queue.py`：
- `aio_pika.connect_robust` 惰性连接，发布启用 publisher confirm 与 persistent delivery；
- 消息 envelope：`{task_id, routing_key, retry, created_at, payload}`；
- `publish_task(routing_key, payload, task_id) -> bool`，未配置、关闭或失败返回 False，不阻断主流程；
- 声明 durable topic exchange、durable 工作队列、retry queue（TTL 延迟回主队列）与 DLQ `ssj.dead_letter`；
- worker 手动 ACK；handler 成功后 ACK；失败按 retry 计数投递 retry queue，超过 `mq_retry_max` 投递 DLQ 后 ACK 原消息；
- `register_task_handler(routing_key, handler)` 按 routing key 注册/分发；本期注册 `task.after_turn`，其余任务只预留常量和扩展点；
- worker 由 `main.py` lifespan 启停，连接失败仅告警不阻断启动。

## 五、Outbox 本地消息表（精简字段）

在 `app/infra/tables.py` 新增 `TaskOutbox(AuditMixin, Base)`，表名 `task_outbox`：

- `id`: Integer PK autoincrement
- `task_id`: String(36) unique index not null，消息 ID（UUID4）
- `exchange_name`: String(100) not null default ""，交换机
- `routing_key`: String(100) not null default ""，消息路由 key 兼任务类型
- `payload_json`: MEDIUMTEXT（MySQL）/ Text not null default "{}"，消息内容
- `status`: String(16) not null default "pending"，pending / sending / sent / failed / acked
- `attempts`: Integer not null default 0，投递/重发尝试次数
- `next_retry_at`: DateTime nullable，下次可投递时间
- `last_error`: String(500) default ""，最近一次失败原因
- `sent_at`: DateTime nullable，发送成功（publisher confirm 或本地降级执行成功）时间
- `acked_at`: DateTime nullable，消费端处理成功并 ACK 时间
- AuditMixin：created_at / updated_at / created_by / updated_by / is_deleted / deleted_at

索引：`task_id` 唯一索引；复合索引 `(status, next_retry_at, id)`；`routing_key` 普通索引。

同事务写入：`_finish_turn` 的独立短事务同时写 assistant 消息、更新会话标题/工作流字段、插入 `task_outbox`（task_id=uuid、exchange_name=settings.mq_exchange_name、routing_key=task.after_turn、payload_json）；即使 RabbitMQ 未配置也写 outbox，由 relay 本地降级执行；`_schedule_after_turn` 改为提交后唤醒 relay 并保留定时轮询兜底。

## 六、OutboxRelay 定时巡检、重发与清理（本次重点补齐）

新增 `app/infra/outbox.py`，由 `main.py` lifespan 启动/优雅停止，每 `outbox_poll_interval_sec`（默认 1.0 秒）执行一轮，支持事件唤醒并先做状态恢复：

1. **发送中卡死恢复**：扫描 `status='sending'` 且 `updated_at < now - outbox_lease_sec` 的行；未超 `outbox_max_attempts` 则重置为 `pending`（`next_retry_at=now`），超限则标 `failed` 并记录 `last_error`。
2. **待投递扫描**：取 `status='pending' AND (next_retry_at IS NULL OR next_retry_at <= now) AND is_deleted=0`，按 id 排序取 `outbox_batch_size`。
3. **已发送未签收超时重发**：扫描 `status='sent' AND acked_at IS NULL AND sent_at < now - outbox_ack_timeout_sec`（默认 300 秒）的记录；未超 `outbox_max_attempts` 并且 attempts 未达上限时重置为 `pending`、`next_retry_at=now`、记录 `last_error='签收超时，重新投递'`；attempts 已达上限则直接标 `failed`，避免毒消息无限重发。重发使用同一 `task_id`，消费端幂等防止重复业务执行。
4. **认领**：短事务将命中 pending 行更新为 `status='sending'`、`attempts+=1`（updated_at 自动刷新）并提交；MySQL 使用 `SELECT ... FOR UPDATE SKIP LOCKED`，SQLite 测试降级普通查询。
5. **投递**：不在数据库事务中执行。RabbitMQ 可用时调用 `publish_task(routing_key, payload, task_id)`，publisher confirm 成功才算成功；RabbitMQ 未配置/关闭时执行已注册 handler 本地降级（after_turn 使用 `asyncio.to_thread(run_after_turn, ...)`），受 worker 并发限制。
6. **结果回写**：成功投递到 RabbitMQ 则 `status='sent'`、`sent_at=now`；本地降级执行成功则 `status='acked'`、`sent_at=now`、`acked_at=now`（本地无消费者 ACK，直接视为已完成签收，便于后续清理）；失败记录 `last_error`，未超 `outbox_max_attempts` 回 `pending` 并按指数退避设置 `next_retry_at`，超限则 `failed` 并写告警日志。
7. **消费端签收/失败回写**：RabbitMQ worker 业务 handler 成功后 best-effort 用独立短事务按 `task_id` 更新 outbox 为 `acked`、`acked_at=now`；业务失败超过 `mq_retry_max` 转入 DLQ 后 best-effort 将 outbox 更新为 `failed`、`last_error='消费重试耗尽，进入死信队列'`（消息已进 DLQ，状态表可见便于人工处理）。消费幂等使用 Redis `SETNX mq:done:{task_id}`（TTL 24 小时），Redis 不可用依赖业务幂等。
8. **定时清理**：每轮或按清理周期执行；仅自动软删已完成消费的 `status='acked'` 且 `acked_at < now - outbox_retention_days`（默认 7 天）的记录（更新 `is_deleted=True`、`deleted_at`）；`pending/sending/sent` 不清理；`failed` 保留供人工排查与重试，单独配置 `outbox_failed_retention_days`（默认 30 天）后才清理。
9. **人工处理与重试**：新增 `backend/scripts/outbox_retry.py`，提供 `list-failed`（分页列出 failed 记录，含 task_id、routing_key、attempts、last_error、时间）、`retry --task-id`、`retry-all` 命令；调用仓储函数把 `failed` 重置为 `pending`（`attempts=0`、`next_retry_at=NULL`、`last_error=""`、清空旧的 acked_at/sent_at），relay 下一轮自动重发，直到成功或再次超限；本地无 RabbitMQ 时同样由 relay 降级执行。自动重试均有次数上限，超过后进入 failed 由人工介入，避免无限毒消息循环。

新增配置：`outbox_ack_timeout_sec: int = 300`、`outbox_failed_retention_days: int = 30`；沿用 `outbox_poll_interval_sec=1.0`、`outbox_batch_size=20`、`outbox_max_attempts=10`、`outbox_retry_base_sec=5.0`、`outbox_retention_days=7`、`outbox_lease_sec=120`。

## 七、功能 MQ 接入边界

- 本期接入：助手回合后摘要/长期记忆反思（Outbox + RabbitMQ `task.after_turn`）。
- 后续扩展：膳食方案生成（预留 `task.meal_plan`，须同步改前端任务轮询与草稿恢复）；周报批量（`task.weekly_report`）；识别、导出（`task.recognition`、`task.export`）；本期只预留路由常量与 handler 注册扩展。
- 不接 MQ：核心对话与确认卡、流式菜谱/吃什么呢/烹饪助手、拍照识别/配料表/外卖单/冰箱拍照即时接口、知识问答、单次营养周报、功能使用记录写入。

## 八、目录结构

```
backend/
├── main.py                                  # [MODIFY] lifespan 启动/停止 RabbitMQ worker 与 OutboxRelay（失败告警不阻断）
├── pyproject.toml                           # [MODIFY] 增加 aio-pika 依赖，确认 httpx 声明
├── app/
│   ├── common/concurrency.py                # [NEW] AgentConcurrencyLimiter：按事件循环惰性创建 Semaphore，slot() 等待超时与释放
│   ├── core/config.py                       # [MODIFY] 新增 Agent 并发、httpx、SQLAlchemy 连接池、RabbitMQ、Outbox/巡检/清理配置
│   ├── infra/
│   │   ├── db.py                            # [MODIFY] SessionProvider/open_session；create_engine 显式连接池参数
│   │   ├── tables.py                        # [MODIFY] 新增 TaskOutbox 表（精简字段与索引）
│   │   ├── task_queue.py                    # [NEW] aio-pika 发布/消费/手动 ACK/retry queue/DLQ/handler 注册/降级
│   │   └── outbox.py                        # [NEW] Outbox 写入、OutboxRelay（认领/投递/超时重发/租约恢复/清理/人工重试函数）
│   ├── llm/chat.py                          # [MODIFY] 单例 httpx Client/AsyncClient 注入 ChatOpenAI
│   ├── tools/                               # [MODIFY] assistant.py 与 fridge/meals/profile/nutrition/meal_plan/kitchen/guide/shiyun/memory 按次短会话
│   └── modules/
│       ├── assistant/router.py              # [MODIFY] 去掉流式外层 session_scope；接入 Semaphore slot、busy 错误事件、finally 释放
│       ├── assistant/service.py             # [MODIFY] 阶段短事务；_finish_turn 同事务写 Outbox；_schedule_after_turn 唤醒 relay
│       └── meal_plan/{router.py,service.py} # [MODIFY] generate/preview 跨 await 长事务改阶段短事务
├── scripts/outbox_retry.py                  # [NEW] list-failed / retry --task-id / retry-all 人工处理脚本
└── tests/
    ├── test_assistant_hitl.py               # [MODIFY] 适配短事务，补断连不丢用户消息、resume 短事务测试
    ├── test_assistant_write.py              # [MODIFY] 验证工具短会话与确认后提交不回归
    ├── test_assistant_memory.py             # [MODIFY] 适配短会话与 Outbox 调度
    └── test_concurrency_and_pools.py        # [NEW] 信号量、httpx、连接池、RabbitMQ、Outbox 字段/巡检/重发/人工重试/清理测试
```

## 九、验证策略

- P0：假 provider 追踪会话打开/关闭，验证 LLM 流式等待期间无长会话；验证 `_begin_turn` 后用户消息已提交；模拟 GeneratorExit 后消息仍在；覆盖 `resume_stream` 与 `meal_plan` 路由短事务。
- 信号量：低并发配置下并发请求不超过上限；等待超时返回 42900；结束后释放；跨事件循环可创建。
- 连接池：断言 ChatOpenAI 注入的 httpx Limits 与超时配置一致且保持单例；断言 `_ensure_engine` 连接池参数生效。
- RabbitMQ/Outbox：验证字段与索引；验证 `_finish_turn` 在同一事务写 assistant 消息与 Outbox；fake publisher/handler 覆盖认领、发布成功标 sent、失败退避、超限 failed、sending 按 updated_at 恢复、本地降级执行成功标 acked、worker 成功标 acked、DLQ 回写 failed、sent 超时未签收重置 pending 并累计 attempts、attempts 超限直接 failed、人工重试把 failed 重置为 pending 且 attempts 归零、清理只软删过期 acked 记录并保留 failed/pending/sending、消费 task_id 幂等与多任务 handler 注册。
- 全量回归：后端 `pytest` 当前 169 项加新增全部通过；前端 `npm run build` 通过；测试不依赖真实 RabbitMQ 服务。