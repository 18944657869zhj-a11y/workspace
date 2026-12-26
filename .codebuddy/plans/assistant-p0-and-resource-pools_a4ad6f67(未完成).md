---
name: assistant-p0-and-resource-pools
overview: 改造助手流式接口的数据库事务生命周期（P0），并配套增加全局 Agent 并发信号量、显式 httpx 连接池配置和 SQLAlchemy 同步连接池配置，形成一套可压测的并发资源治理方案。
todos:
  - id: p0-session-provider
    content: 新增 SessionProvider 并改造工具层按次短会话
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
  - id: verify-all
    content: 补齐单测并运行后端全量测试与前端构建
    status: pending
    dependencies:
      - agent-semaphore
      - pools-config
---

## 用户需求

在已删除非流式助手接口、保留两个 SSE 流式接口的基础上，完成以下并发与资源治理改造：

1. **P0：助手流式接口短事务改造**

- 解决 `chat/stream`、`resume/stream` 在整个 SSE 流式期间持有数据库会话和未提交事务的问题；
- LLM 调用和流式等待期间不长期占用数据库连接；
- 用户消息在进入图执行前及时提交，客户端断开或流式异常时不被回滚；
- 保持现有用户可见行为不变，现有业务接口与测试不回归。

2. **全局 Agent 并发信号量**

- 通过 `asyncio.Semaphore` 限制全站同时执行的 Agent 请求数量，示例上限 20；
- 信号量覆盖整段流式 Agent 执行，结束后释放；
- 超限时给出可读提示，不无限排队堆积，并与现有按用户 Redis 频率限流区分职责。

3. **大模型 HTTP 连接池显式配置**

- 为 LangChain `ChatOpenAI` 注入单例 `httpx` 客户端，显式配置最大连接数、keepalive 连接数与连接/读取超时；
- 保留现有 90 秒级别的流式读取能力，不照搬 30 秒总超时；
- 维持模型客户端单例，避免每请求新建连接池。

4. **SQLAlchemy 同步连接池显式配置**

- 在现有同步 `create_engine` 上显式配置 `pool_size`、`max_overflow`、`pool_timeout`、`pool_recycle`；
- 本次不做 AsyncEngine 全量迁移，避免引入 aiomysql、AsyncSession 及全仓异步化风险。

5. **验证**

- 新增/调整单元测试覆盖 P0 短事务、信号量并发限制、httpx 配置与连接池配置；
- 后端全量测试与前端构建均需通过，并提供压测或手工验证建议。

## 总体方案

本次仍采用同步 SQLAlchemy 栈，不迁移 AsyncEngine。核心思路是把三类资源分开治理：

- **数据库连接**：通过短事务和按次短会话释放；同步连接池显式配置上限；
- **Agent 并发**：通过全站 `asyncio.Semaphore` 限制同时运行的流式对话数量；
- **外部 LLM HTTP 连接**：通过单例 `httpx.AsyncClient` 的 Limits 和超时管理连接复用。

## 一、P0：流式助手短事务与会话生命周期改造

### 现状问题

`backend/app/modules/assistant/router.py` 目前用 `with session_scope() as session:` 包住整个 `chat_stream` / `resume_stream` 生成器；`AssistantService` 在流式期间一直使用同一个 `Session`，包括 `_begin_turn` 写入、工具查询写入、`enrich_interrupt`、`_finish_turn`。LLM 调用期间事务未提交、连接不释放，并发时会挤占连接池；客户端断开时已写用户消息可能回滚。

### 推荐实现：短事务 + SessionProvider

在 `backend/app/infra/db.py` 增加轻量会话提供者：

- `SessionProvider` 支持两种输入：`Session` 实例（用于兼容现有测试，用 `nullcontext` 包装）或 `Callable[[], ContextManager[Session]]`（生产环境传 `session_scope`）；
- 提供 `open_session(provider)` 统一取得短会话；
- 每个短会话内部保持“成功提交、异常回滚、finally 关闭”的既有语义。

改造工具层：

- `backend/app/tools/assistant.py` 的 `build_assistant_tools(session_or_provider, user_id)` 支持 Session 或 provider；
- 各 `backend/app/tools/*_tools(provider, user_id)`（fridge、meals、profile、nutrition、meal_plan、kitchen、guide、shiyun、memory 等）将闭包捕获的 `session` 改为 provider；
- 每个工具的实际执行体用 `with open_session(provider) as session:` 获取短会话，执行完立即提交并释放连接；
- `guard_write` 与 `run_write` 经 `invoke_tool` 调用原始工具时同样使用 provider，确认前不落库、确认后按短事务提交。

改造 `backend/app/modules/assistant/service.py`：

- 流式入口 `chat_stream` / `resume_stream` 接受 provider，不再依赖跨 `await` 的长 `Session`；
- `_begin_turn` 拆分为短事务读数据与短事务写用户消息：

1. 短会话读取会话、历史、档案、记忆等，生成纯数据上下文（row_id、previous/active workflow 字符串、packed messages 等，不返回需要跨会话使用的 ORM 实例）；
2. 关闭该短会话后再执行 `rewrite_packed_user` 等可能调用模型的步骤，避免持有数据库连接；
3. 短事务写入用户消息并提交，保证进入图执行前用户消息已落库；

- 图流式执行期间不持有数据库会话，工具按 provider 各自短事务；
- `interrupt` 分支的 `enrich_interrupt` 使用独立短事务；
- `_finish_turn` 使用独立短事务重新加载会话行，写 assistant 消息、更新会话标题和工作流字段并提交；
- `_schedule_after_turn` 不再假设 `self.session` 未提交，后台摘要/记忆任务使用独立会话；
- `resume_stream` 的 pending 查询、决策归一化、interrupt 补全、`_finish_turn` 均使用短事务；
- 现有测试仍可传 `db Session` 给 `AssistantService` 与 `build_assistant_tools`，通过 `nullcontext` 保持原行为。

改造 `backend/app/modules/assistant/router.py`：

- 移除 `assistant_chat_stream` / `assistant_chat_resume_stream` 外层包住异步生成器的 `with session_scope()`；
- 保留流式前 `_ensure_session` 所需的短事务；
- 客户端断开时不再由外层长事务决定提交或回滚，用户消息已提前提交，后续缺失回答可按业务状态处理；
- 保持只保留两个流式路由，不恢复非流式接口。

## 二、全局 Agent 并发信号量

在 `backend/app/core/config.py` 增加配置（默认值可按需要调整）：

- `agent_max_concurrency: int = 20`
- `agent_acquire_timeout_sec: float = 3.0`

新增 `backend/app/common/concurrency.py`（或同层模块）：

- 提供 `AgentConcurrencyLimiter`，内部按当前事件循环惰性创建 `asyncio.Semaphore`，避免测试中多次 `asyncio.run` 触发“绑定到不同事件循环”的问题；
- 提供异步上下文管理器 `slot()`：
- `asyncio.wait_for(semaphore.acquire(), timeout)` 成功则持有，退出时 `release()`；
- 获取超时返回 busy 信号，不无限排队。

在 `backend/app/modules/assistant/router.py` 的两个流式路由中：

- 在开始消费流式生成器前获取一个 slot，整个 SSE 生命周期结束（正常、异常、取消）都在 `finally` 中释放；
- 超限时直接返回可读错误事件：`error_event("当前咨询人数较多，请稍后再试", code=42900)`，不进入图执行；
- 与 `enforce_llm_rate_limit` 保持分工：Redis 限流负责每用户每分钟频率，Semaphore 负责全站同时执行并发数。

前端 `AssistantOverlay.vue` 现有 `applyStreamEvent` 已在 `error` 事件时设置提示文本，若需要可补充明确的 toast 提示，但不改动主要交互。

## 三、httpx 连接池配置

修改 `backend/app/llm/chat.py`：

- 在 `backend/app/core/config.py` 增加配置：
- `llm_http_max_connections: int = 100`
- `llm_http_max_keepalive_connections: int = 20`
- `llm_http_connect_timeout_sec: float = 5.0`
- `llm_http_read_timeout_sec: float = 90.0`
- `llm_http_pool_timeout_sec: float = 10.0`
- 提供 `@lru_cache` 单例的同步/异步 `httpx.Client` / `httpx.AsyncClient`：
- 使用 `httpx.Limits(max_connections=..., max_keepalive_connections=...)`；
- 使用 `httpx.Timeout(connect=短超时, read=读超时, write=30, pool=连接池等待超时)`；
- 在 `_build` 构造 `ChatOpenAI` 时传入 `http_client` 与 `http_async_client`，并将模型请求超时与读取超时配置保持一致，保留现有 `max_retries=1`、`extra_body={"enable_thinking": False}`；
- 保持 `get_chat_model` / `get_vision_model` 的 `@lru_cache` 单例，确保连接池真正被复用；
- 确认 `pyproject.toml` 显式包含 `httpx` 依赖；`ChatOllama` 暂不改造，避免扩大范围；
- 注意不把 `timeout` 设为 30 秒，避免菜谱/多模态/流式请求被提前断开。

## 四、SQLAlchemy 同步连接池配置

在 `backend/app/core/config.py` 增加：

- `db_pool_size: int = 20`
- `db_max_overflow: int = 10`
- `db_pool_timeout: int = 30`
- `db_pool_recycle: int = 1800`

修改 `backend/app/infra/db.py` 的 `_ensure_engine`：

```
create_engine(
    settings.database_url,
    pool_pre_ping=True,
    future=True,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout,
    pool_recycle=settings.db_pool_recycle,
)
```

说明：默认最大连接为 pool_size 加 max_overflow，与全局 Agent 并发上限一起控制资源；测试自建 SQLite 引擎不受影响；本次不引入 AsyncEngine。

## 五、目录结构

```
backend/
├── app/
│   ├── common/
│   │   └── concurrency.py                 # [NEW] 基于 asyncio.Semaphore 的 Agent 并发限制器，支持按事件循环惰性初始化与等待超时
│   ├── core/
│   │   └── config.py                      # [MODIFY] 新增 Agent 并发、httpx 连接池与超时、SQLAlchemy 连接池配置项
│   ├── infra/
│   │   └── db.py                          # [MODIFY] 新增 SessionProvider/open_session；create_engine 显式配置 pool_size/max_overflow/pool_timeout/pool_recycle
│   ├── llm/
│   │   └── chat.py                        # [MODIFY] 创建单例 httpx Client/AsyncClient 并注入 ChatOpenAI，配置 Limits 与分层超时
│   ├── tools/
│   │   ├── assistant.py                   # [MODIFY] build_assistant_tools 支持 Session 或 SessionProvider，兼容现有测试
│   │   ├── fridge.py                      # [MODIFY] 工具闭包改为 provider，每次工具调用短会话执行
│   │   ├── meals.py                       # [MODIFY] 同上
│   │   ├── profile.py                     # [MODIFY] 同上
│   │   ├── nutrition.py                   # [MODIFY] 同上
│   │   ├── meal_plan.py                   # [MODIFY] 同上
│   │   ├── kitchen.py                     # [MODIFY] 同上（按实际使用 session 的工具调整）
│   │   ├── guide.py                       # [MODIFY] 同上（按实际使用 session 的工具调整）
│   │   ├── shiyun.py                      # [MODIFY] 同上（按实际使用 session 的工具调整）
│   │   └── memory.py                      # [MODIFY] 同上（按实际使用 session 的工具调整）
│   └── modules/
│       └── assistant/
│           ├── router.py                  # [MODIFY] 去掉流式生成器外层 session_scope；接入 Agent 并发信号量、超限错误事件与释放
│           └── service.py                 # [MODIFY] chat_stream/resume_stream 改为短事务阶段式执行，工具使用 provider，完成/中断/异常均不持有长会话
└── tests/
    ├── test_assistant_hitl.py             # [MODIFY] 兼容短会话/流式改造，补充 P0 生命周期与断连不丢用户消息测试
    ├── test_assistant_write.py            # [MODIFY] 确认工具短会话与写流程确认后提交行为不回归
    ├── test_cache_rate_limit.py           # [MODIFY/REFERENCE] 保持 Redis Lua 限流测试通过；可复用限流测试风格
    └── test_concurrency_and_pools.py      # [NEW] 覆盖信号量并发上限与超时释放、httpx Limits/超时配置、SQLAlchemy 连接池参数读取
```

## 六、验证与测试策略

- **P0 单测**：
- 用可追踪打开/释放次数的假 provider 或测试会话验证：`stream_assistant` 等待期间不存在打开的长会话；
- 验证 `_begin_turn` 的用户消息在进入图执行前已提交；
- 模拟流式生成器主动关闭（GeneratorExit/客户端断开），用户消息仍存在；
- 覆盖 `resume_stream` 的 pending 查询、确认后的短事务提交。
- **信号量单测**：
- 低并发上限配置下并发启动多个流式请求，验证同时进入生成器的数量不超过上限；
- 验证等待超时返回 busy 提示，以及完成后 slot 被释放；
- 验证不同事件循环下可正常创建和使用 Limiter。
- **配置单测**：
- 检查 `ChatOpenAI` 构造时传入的 `http_async_client`/Limits/超时与配置一致，且模型客户端仍为单例；
- 检查 `_ensure_engine` 使用配置的 `pool_size`/`max_overflow` 等参数（可通过 engine.pool 属性或构造参数断言）。
- **回归**：
- 后端全量 `pytest`（当前 169 项基础上新增测试全部通过）；
- 前端 `npm run build` 通过；
- 手工/压测建议：后端启动后用并发 SSE 请求脚本测试 30 个同时请求，观察 MySQL 连接数与 Semaphore 超限提示，确认 MySQL 连接数不再随流式 LLM 等待时间线性累积。

## 七、边界与注意事项

- 保持 `AssistantService(session, checkpointer)` 构造与既有方法签名对测试兼容；流式入口接受 provider 或通过新 helper 创建；
- 所有短事务内部保持“异常回滚、finally close”，不得吞掉业务异常；
- `rewrite_packed_user`、记忆摘要、后台反思等可能调用模型的步骤不放在持有数据库连接的上下文内；
- 信号量只包裹 Agent 流式入口，避免误伤普通查询、健康检查、静态资源；
- 本次不删除 runtime 底层 `run_assistant` / `resume_assistant` 测试辅助函数（如用户后续要求彻底移除可另行处理）；
- 所有新增配置提供合理默认值，不强制修改 `.env` 即可运行；同步引擎与 httpx 客户端保持进程级单例，避免重复创建连接池。