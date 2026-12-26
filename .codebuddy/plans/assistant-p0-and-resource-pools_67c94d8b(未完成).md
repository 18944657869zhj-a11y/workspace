---
name: assistant-p0-and-resource-pools
overview: 在前序 P0 流式短事务、全局 Agent 信号量、httpx/SQLAlchemy 连接池计划基础上，将 MQ 方案统一调整为 RabbitMQ（aio-pika）：本期先迁移助手回合后摘要/长期记忆反思，并预留方案生成、周报批量、识别、导出等多任务路由与重试/死信架构。
todos:
  - id: p0-session-provider
    content: 新增 SessionProvider/open_session 并在工具层改为按次短会话
    status: pending
  - id: p0-stream-tx
    content: 重构助手流式短事务并移除路由外层长会话，修复 meal_plan 路由跨 await 长事务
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
  - id: mq-rabbitmq-after-turn
    content: 新增 aio-pika RabbitMQ 任务队列与多任务路由，迁移 after_turn 摘要/记忆反思并支持降级回退
    status: pending
    dependencies:
      - p0-stream-tx
  - id: verify-all
    content: 补齐 P0、信号量、连接池、RabbitMQ 单测并运行后端全量测试与前端构建
    status: pending
    dependencies:
      - agent-semaphore
      - pools-config
      - mq-rabbitmq-after-turn
---

## 功能概述

在已删除非流式助手接口、仅保留两个 SSE 流式接口（`POST /api/assistant/chat/stream`、`POST /api/assistant/chat/resume/stream`）的基础上，完成助手流式链路的数据库事务治理、并发资源治理，并引入可扩展的 RabbitMQ 异步任务基础设施。

## 核心功能

- **P0 流式短事务**：流式对话期间不再长期持有数据库 Session 与未提交事务；LLM 等待期间不占数据库连接；用户消息进入图执行前落库，客户端断开不回滚；保留现有业务行为与接口返回不变。
- **全局 Agent 并发限制**：可配置 `asyncio.Semaphore` 限制全站同时执行的流式 Agent 请求数，超限返回可读提示，不无限排队；与按用户 Redis 频率限流区分职责。
- **大模型 HTTP 连接池**：为 `ChatOpenAI` 注入单例 `httpx` 客户端，显式配置最大连接数、keepalive 连接数与连接/读取超时，保持 90 秒级流式读取能力。
- **SQLAlchemy 同步连接池**：在现有同步引擎上显式配置 `pool_size`、`max_overflow`、`pool_timeout`、`pool_recycle`，不做 AsyncEngine 迁移。
- **RabbitMQ 异步任务基础设施**：使用 RabbitMQ（`aio-pika`）搭建可扩展的多任务队列，预留方案生成、周报批量、识别、导出等任务类型；本期仅将助手回合后摘要/长期记忆反思迁移为 MQ 任务，RabbitMQ 未配置或不可用时自动降级为现有后台线程；顺手修复膳食方案路由跨 `await` 的长事务。
- **验证**：新增 P0、信号量、连接池、RabbitMQ 队列与降级/幂等测试，后端全量测试与前端构建通过。

## 技术栈

- Python 3.14 + FastAPI + LangGraph + 同步 SQLAlchemy(MySQL) + 现有 `redis>=8.2.1`
- RabbitMQ 客户端新增 `aio-pika`
- HTTP 连接池：`httpx.Client` / `httpx.AsyncClient` 单例注入 `ChatOpenAI`
- 不迁移 AsyncEngine，Redis 继续负责缓存、滑动窗口限流与轻量幂等标记

## 实施方案

### 1. P0：流式助手短事务与会话生命周期改造

- `app/infra/db.py` 新增 `SessionProvider` 与 `open_session(provider)`：
- provider 支持现有 `Session` 实例（测试兼容，使用 `nullcontext`）或可调用上下文管理器（生产传 `session_scope`）；
- `open_session` 统一返回短会话，保持成功提交、异常回滚、finally 关闭的语义。
- 工具层改造：`build_assistant_tools(session_or_provider, user_id)` 兼容 Session 与 provider；`app/tools/*.py` 中工具闭包不再长期捕获 Session，而是在每个工具执行体内 `with open_session(provider) as session:` 取短会话，完成查询/写入即提交释放；`guard_write`、`run_write` 与 `invoke_tool` 路径同步适配，确认前不落库、确认后按短事务提交。
- `AssistantService` 改造：
- `chat_stream` / `resume_stream` 按阶段使用短事务，不跨 `await` 持有 Session；
- `_begin_turn` 拆分：短会话读取会话、历史、档案、记忆并转纯数据（row_id、previous/active workflow、packed messages 等，不返回跨会话 ORM 对象）→ 关闭会话后执行 `rewrite_packed_user` → 短事务写入用户消息并提交；
- 图执行期间工具各自短事务；`interrupt` 的 `enrich_interrupt` 使用独立短事务；
- `_finish_turn` 独立短事务重新加载会话行并写助手消息、标题、工作流字段；
- `_schedule_after_turn` 不再依赖未提交的 `self.session`，内部独立处理；
- `resume_stream` 的 pending 查询、决策归一化、interrupt 补全、`_finish_turn` 均使用短事务。
- `assistant/router.py` 去掉包住流式生成器的 `with session_scope()`，仅保留流式前 `_ensure_session` 所需短事务；保持只保留两个流式路由。
- `meal_plan/router.py` 将 `/generate`、`/preview` 外层跨 `await` 的 `with session_scope()` 改为阶段短事务，不改变接口返回。

### 2. 全局 Agent 并发信号量

- `config.py` 新增 `agent_max_concurrency: int = 20`、`agent_acquire_timeout_sec: float = 3.0`。
- 新增 `app/common/concurrency.py`：
- `AgentConcurrencyLimiter` 按当前事件循环惰性创建 `asyncio.Semaphore`，避免测试多次 `asyncio.run` 的事件循环绑定问题；
- 提供异步上下文 `slot()`：`asyncio.wait_for(semaphore.acquire(), timeout)`，超时返回 busy，退出时释放。
- 两个流式路由在开始消费生成器前获取 slot，整个 SSE 生命周期（正常/异常/取消）在 `finally` 释放；超限直接返回 `error_event("当前咨询人数较多，请稍后再试", code=42900)`，不进入图执行。

### 3. httpx 连接池

- `config.py` 新增：`llm_http_max_connections=100`、`llm_http_max_keepalive_connections=20`、`llm_http_connect_timeout_sec=5.0`、`llm_http_read_timeout_sec=90.0`、`llm_http_pool_timeout_sec=10.0`。
- `app/llm/chat.py` 增加 `@lru_cache` 的 `get_http_client()` / `get_async_http_client()`，使用 `httpx.Limits(max_connections=..., max_keepalive_connections=...)` 与 `httpx.Timeout(connect=5, read=90, write=30, pool=10)`；
- `_build` 构造 `ChatOpenAI` 时传入 `http_client`、`http_async_client`，保留 `timeout=90`、`max_retries=1`、`extra_body={"enable_thinking": False}`；保持 `get_chat_model` / `get_vision_model` 的 `@lru_cache` 单例；`ChatOllama` 不改；确认 `pyproject.toml` 显式声明 `httpx`。

### 4. SQLAlchemy 同步连接池

- `config.py` 新增 `db_pool_size=20`、`db_max_overflow=10`、`db_pool_timeout=30`、`db_pool_recycle=1800`。
- `app/infra/db.py` 的 `_ensure_engine` 将上述参数传入 `create_engine`，保留 `pool_pre_ping=True`、`future=True`；测试自建 SQLite 引擎不受影响。

### 5. RabbitMQ 任务队列与功能接入边界

#### 5.1 架构与配置

- 在 `pyproject.toml` 增加 `aio-pika` 依赖。
- `config.py` 新增配置：
- `rabbitmq_url: str = ""`（为空视为未启用，自动降级）
- `mq_enabled: bool = True`
- `mq_exchange_name: str = "ssj.tasks"`（durable topic exchange）
- `mq_retry_max: int = 3`、`mq_retry_delay_ms: int = 5000`、`mq_worker_prefetch: int = 4`、`mq_worker_concurrency: int = 4`
- 预留路由键常量：`task.after_turn`、`task.meal_plan`、`task.weekly_report`、`task.recognition`、`task.export`
- 新增 `app/infra/task_queue.py`：
- 使用 `aio_pika.connect_robust` 惰性连接；publisher confirm + persistent delivery；消息 envelope JSON：`{task_id, type, payload, retry, created_at}`；
- 提供 `enqueue_task(task_type, payload) -> bool`；当 `rabbitmq_url` 为空、`mq_enabled=False`、连接/发布失败时返回 False，不抛异常阻塞主流程；
- 声明 durable topic exchange、按 routing key 绑定 durable 工作队列；配置 retry 队列（TTL + 死信回主队列）与死信队列 `ssj.dlx` / `ssj.dead_letter`；
- worker 使用手动 ACK，失败时按 `retry` 计数重新投递延迟队列，超过 `mq_retry_max` 转入 DLQ 后 ACK 原消息；处理异常不阻塞其他消息；
- 提供 handler 注册表（`register_task_handler(task_type, handler)`），支持任务类型扩展；本期注册 `after_turn`，其余任务类型仅预留路由常量与扩展点，不接 producer；
- worker 提供启动/优雅停止接口，支持在 `main.py` lifespan 中消费；连接失败只告警、不阻断应用启动。

#### 5.2 after_turn 迁移

- `_schedule_after_turn`：先提交本轮账本（不再依赖长 Session），尝试 `enqueue_task("after_turn", {user_id, session_id, message, answer, intent, task_id})`；
- RabbitMQ 未配置/入队失败/`mq_enabled=False` 时回退现有 `asyncio.create_task(asyncio.to_thread(run_after_turn, ...))`；
- worker 消费后通过 `asyncio.to_thread(run_after_turn, ...)` 执行（内部已有独立 `session_scope` 短事务），任务失败不影响主回答；
- 幂等去重：基于 `task_id` 使用 Redis `SET NX` 标记（键如 `mq:done:{task_id}`，带 TTL），Redis 不可用时依赖业务幂等并记录日志，避免重复消费重复写记忆。

#### 5.3 功能 MQ 接入盘点（写入实现边界）

| 功能 | 是否接 MQ | 结论 |
| --- | --- | --- |
| 助手回合后摘要/长期记忆反思 | 本期接入 | 非实时、含 LLM 调用、当前 fire-and-forget 会丢任务；迁移到 RabbitMQ `task.after_turn` |
| 膳食方案生成/预览/换菜 | 后续可接 | 需前端改为任务轮询/进度与草稿恢复；本期仅修其路由跨 await 长事务，预留 `task.meal_plan` |
| 周报批量 | 后续可接 | 后续作为 `task.weekly_report` 批量任务接入；当前单次周报仍同步 |
| 识别/导出 | 后续可接 | 预留 `task.recognition`、`task.export` 路由键，本期不改现有即时识别接口 |
| 营养周报单次、知识问答、流式菜谱/吃什么呢/烹饪助手、核心对话与确认卡、使用记录写入 | 不接 | 实时/短请求/依赖 SSE 与 LangGraph HITL checkpoint |


### 6. 性能与可靠性说明

- 大模型等待期间不持有数据库连接，短事务显著降低连接池占用；Semaphore 防止 Agent 并发雪崩；httpx 单例连接池复用 TCP；RabbitMQ 将非实时后台任务从请求链路解耦，支持持久化、确认、重试与死信。
- 新增配置均有合理默认值，不强制修改 `.env`；本地无 RabbitMQ 时自动降级，单元测试不依赖真实 broker。

## 目录结构

```
backend/
├── main.py                                  # [MODIFY] lifespan 启动/停止 RabbitMQ worker（失败只告警）
├── pyproject.toml                           # [MODIFY] 增加 aio-pika 依赖，确认 httpx 声明
├── app/
│   ├── common/
│   │   └── concurrency.py                   # [NEW] AgentConcurrencyLimiter：按事件循环惰性创建 Semaphore，slot() 等待超时与释放
│   ├── core/
│   │   └── config.py                        # [MODIFY] 新增 Agent 并发、httpx、SQLAlchemy 连接池、RabbitMQ/MQ 配置项
│   ├── infra/
│   │   ├── db.py                            # [MODIFY] SessionProvider/open_session；create_engine 显式连接池参数
│   │   └── task_queue.py                    # [NEW] aio-pika RabbitMQ 封装：入队、消费、手动 ACK、重试队列、DLQ、handler 注册、降级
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
│       │   └── service.py                   # [MODIFY] chat_stream/resume_stream 阶段短事务；_schedule_after_turn 接 RabbitMQ 并入队失败回退线程
│       └── meal_plan/
│           └── router.py                    # [MODIFY] generate/preview 跨 await 长事务改为阶段短事务
└── tests/
    ├── test_assistant_hitl.py               # [MODIFY] 适配流式短事务，补充断连不丢用户消息、resume 短事务测试
    ├── test_assistant_write.py              # [MODIFY] 验证工具短会话与写流程确认提交不回归
    ├── test_assistant_memory.py             # [MODIFY] 适配短会话与 MQ/线程回退调度
    └── test_concurrency_and_pools.py        # [NEW] 覆盖信号量并发上限与超时、httpx 配置、SQLAlchemy 连接池参数、RabbitMQ 入队/降级/重试/死信/幂等与多任务注册
```

## 验证策略

- P0：用可追踪打开/关闭次数的假 provider 验证 LLM 流式等待期间无长会话；验证 `_begin_turn` 后用户消息已提交；模拟 `GeneratorExit` 后用户消息仍在；覆盖 `resume_stream` 短事务与 `meal_plan` 路由短事务。
- 信号量：低并发配置下并发请求不超过上限；等待超时返回 42900 提示；结束后释放 slot；跨事件循环可正常创建。
- 连接池：断言 `ChatOpenAI` 注入的 httpx 客户端 Limits/超时与配置一致且保持单例；断言 `_ensure_engine` 连接池参数生效。
- RabbitMQ：fake publisher/consumer 覆盖入队、持久化/确认参数、消费执行 `after_turn`、失败重试、超限 DLQ、连接失败返回 False 与线程回退、`task_id` 幂等、预留任务路由常量与 handler 注册；不依赖真实 RabbitMQ 服务。
- 全量回归：后端 `pytest`（当前 169 项 + 新增全部通过）、前端 `npm run build` 通过。