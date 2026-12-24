---
name: assistant-agent-refactor-intent-driven
overview: 对 backend/app/agents 现有 LangGraph 多专科助手架构做诊断，输出一份以「意图驱动」为核心的重构方案文档（含问题诊断、目标与原则、模块划分与职责、冗余清理范围、重构后流程概览、LangGraph 与轻量自研 loop 两种基座对比及推荐、参考 dsh/Hermes/pi 的可借鉴点与适配方式、分阶段执行计划）；本次只交付方案，确认后再实施代码改造。
todos:
  - id: audit-evidence
    content: 用 [skill:ponytail-audit] 与 [subagent:code-explorer] 复核 agents 目录重复、死代码与过度包装证据及精确行号
    status: completed
  - id: write-diagnosis
    content: 撰写文档「架构问题诊断」：规则判定占比失衡、结构与职责、过度包装与限制三节
    status: completed
    dependencies:
      - audit-evidence
  - id: write-design
    content: 撰写重构目标原则、目标目录与模块职责、冗余清理范围（区分删除、合并、降级、重构）
    status: completed
    dependencies:
      - write-diagnosis
  - id: write-frameworks
    content: 撰写 dsh、Hermes、pi 借鉴点与适配方式，以及两种编排基座代价对比与推荐
    status: completed
    dependencies:
      - write-diagnosis
  - id: write-flow
    content: 撰写重构后整体流程与时序、分阶段里程碑、验收口径及风险清单
    status: completed
    dependencies:
      - write-design
      - write-frameworks
  - id: verify-doc
    content: 落盘 docs/assistant-agent-refactor-plan.md 并复核全部路径、符号、行号与实际代码一致
    status: completed
    dependencies:
      - write-flow
---

## 用户需求

用户发现每轮对话回答完之后，后台都会用本地 `qwen2.5:1.5b` 做一次「长期记忆反思」（`memory.reflect`），单次耗时约 3~7 秒，但大多数轮次输出都是 `write=true, items=[]`，收益很低。用户提出：

1. 确认是否是没有关闭思考链导致（实际 `qwen2.5:1.5b` 是非思考模型，慢的原因是每轮无条件调用、输入包含整段助手回答、走本地 CPU 推理）；
2. 参考 Hermes Agent 的长期记忆反思与写入方式；
3. 改造当前实现，分两层：

- P0 降本：反思与摘要改为走主模型 DeepSeek（可配置切回本地 qwen1.5b）；增加触发闸门（信号词优先，无信号时每 4 轮兜底，寒暄/拒答/确认卡/空回答跳过）；截断输入中的助手回答；
- 记忆工具化：新增 Agent 可在对话中直接调用的长期记忆写入工具（Hermes 式顺手记），复用现有过滤规则与 `UserMemory` 表，不做有界条目/add-replace-remove 存储重构。

4. 保持现有记忆注入、过滤、去重语义和对外接口不变；补齐测试并通过全量测试与黄金集门禁。

## 技术栈

- 后端：Python 3.13 + FastAPI + SQLAlchemy + pydantic-settings（现有项目）
- Agent 编排：LangGraph/LangChain，工具通过 `app/tools/assistant.py::build_assistant_tools` 装配
- 模型调用：`app/llm/json.py::invoke_structured` 通过 `feature` 区分主模型（`chat_model` deepseek-v4.1-flash-1214）与本地快模型（`qwen2.5:1.5b`），其中 `_FAST_FEATURES = {"assistant_rewrite", "assistant"}`
- 测试：pytest；黄金集门禁 `evaluation.run --intent-only`

## 实现思路

1. **P0-模型切换**：`memory/recall.py` 的 `reflect_memories`、`summarize_session` 不再固定 `feature="assistant"`（走 qwen1.5b），而是按配置 `memory_reflect_model` 选择：

- 默认 `"main"`：`feature="memory"`（不在 `_FAST_FEATURES` 中，自动走 `get_chat_model()` DeepSeek，单次约 0.6s）；
- 可选 `"fast"`：`feature="assistant"`，回退本地 qwen1.5b。
`run_name` 继续使用 `memory.reflect` / `memory.summarize`。

2. **P0-触发闸门**：新增纯函数（放在 `memory/recall.py`）`should_reflect_memory(message, intent, answer, user_turns, interval, enabled)` 或等价命名的判定函数，规则：

- `memory_reflect_enabled=false` 直接跳过；
- `answer` 为空、`intent` 属于 `chitchat / refuse_or_handoff / label` 时跳过；
- 用户文本命中记忆信号词（喜欢/爱吃/不吃/忌口/过敏/偏好/口味/习惯/每天/总是/以后/记住/目标/减肥/增重/清淡/少油/少盐/素食等）立即触发；
- 无信号时按会话累计用户轮次（`run_after_turn` 中已有完整消息列表，统计 `role=="user"` 条数即可，无需新增表/缓存）每 `interval` 轮（默认 4）兜底触发一次；
- `_maybe_summarize` 保持不变、不受该闸门影响；`_discard_conflict_memories` 保留。

3. **P0-输入截断**：`reflect_memories` 内部对 `assistant_text` 截断（如 400 字，可配置），保留完整 `user_text`，避免长表格/长回答撑大 prompt 导致 CPU prefill 变慢。
4. **记忆工具化**：

- 新增 `app/tools/memory.py::memory_tools(session, user_id)`，提供 `remember_memory(kind, content)` 工具；
- 工具只从 `kernel.context.current_state()` 取当前 `user_id/session_id`（参数不信任模型），校验 `kind ∈ {taste, avoid, habit, other}`、内容非空且不超过 255 字；
- 复用统一过滤：抽取 `filter_memory_candidate(kind, content, profile)` 到 `memory/memory.py`（内部调用 `allow_memory_write` 与 `memory_conflicts_profile`），`reflect_memories` 与工具共用；
- 通过 `AssistantRepository.get_memory/upsert_memory` 写入（按 kind 覆盖、复用现有表，不新建表）；内容与现有 active 记忆完全相同时返回「已记住/无需重复」，不重复写入；
- 工具是自动写入、不弹确认卡（与现有业务写操作确认卡链路隔离，因为长期记忆属于个性化辅助数据，且保留安全过滤）；失败返回 `{"saved": false, "reason": ...}`，不抛异常阻断回答；
- 在 `build_assistant_tools` 中接入 `memory_tools`；在 `skills/registry.py` 中给非 fixed、非 chitchat 的技能加入 `remember_memory` 白名单（chitchat 保持无工具）；在 `skills/prompts/base.md` 补充一句工具使用口径（只在用户明确表达长期稳定偏好/忌口/习惯/目标时记录，一次性信息不记，写入后简短告知用户）。

5. **配置（`app/core/config.py`）**：新增

- `memory_reflect_enabled: bool = True`
- `memory_reflect_model: str = "main"`（可选 `"main"` / `"fast"`）
- `memory_reflect_interval: int = 4`
- `memory_reflect_answer_chars: int = 400`
默认值即满足用户选择（主模型 + 信号词优先 + 每 4 轮兜底）。

6. **观测**：保持现有 `memory.reflect` / `memory.summarize` 的 Langfuse 名称；工具调用自动落入 `assistant.tool.remember_memory` span 与账本 `agent.tool_calls`；可补充 `metrics.record("memory.tool_saved")` 等轻量指标但不得影响主流程。

## 架构与数据流

```mermaid
flowchart TD
    A[chat / chat_stream 完成] --> B[_finish_turn 落库回答]
    B --> C[_schedule_after_turn 传 user_id/session_id/message/answer/intent]
    C --> D[run_after_turn]
    D --> E[_maybe_summarize 按窗口触发，不受新闸门影响]
    D --> F{should_reflect_memory 闸门}
    F -->|跳过: 寒暄/拒答/标签/空回答/未到轮次且无信号| G[不调用模型]
    F -->|信号词命中 或 每4轮兜底| H[reflect_memories 走主模型 DeepSeek]
    H --> I[截断 assistant 文本 400 字]
    I --> J[filter_memory_candidate 安全过滤]
    J --> K[AssistantRepository.upsert_memory 按 kind 覆盖]
    L[对话内模型调用 remember_memory 工具] --> M[从 ContextVar 取 user_id/session_id]
    M --> J
```

## 执行注意事项

- `feature="assistant"` 同时被意图分类/写轮提示使用，不能整体改成主模型，只能在 `memory/recall.py` 中改用新的 `feature="memory"`（或按配置切换），避免影响意图链路与黄金集。
- `service._maybe_remember` 现有测试直接传入 5 个位置参数，新增参数需带默认值保持兼容；`_schedule_after_turn` 目前被部分测试 monkeypatch 为 `lambda *a, **k: None`，新增 `intent` 参数需用关键字或尾部默认参数传递。
- `run_after_turn` 在后台线程打开新的 `session_scope`，轮次统计直接使用其已读取的 `messages` 列表，不新增数据库列或 Redis 键。
- 新工具写入使用当前请求的 SQLAlchemy `session` 并 `flush`，不自行 `commit`，沿用服务层事务边界；工具异常一律返回 JSON 错误结果，不影响回答。
- `AssistantRepository.upsert_memory` 按 `(user_id, kind)` 唯一覆盖，`kind` 非法或过滤不通过直接返回失败；不要绕过 `allow_memory_write` / `memory_conflicts_profile`。
- 保持 `skills.registry` 中 `chitchat` 无工具的不变量（已有测试断言），记忆工具只加入非 fixed、非 chitchat 的技能白名单。
- 完成后运行全量 pytest 与 `evaluation.run --intent-only`，确认黄金集仍 PASS。

## 目录结构

```
backend/
├── app/
│   ├── core/
│   │   └── config.py                         # [MODIFY] 新增 memory_reflect_enabled/model/interval/answer_chars 配置
│   ├── agents/
│   │   ├── memory/
│   │   │   ├── recall.py                     # [MODIFY] 反思/摘要按配置选主模型 feature="memory"；新增 should_reflect_memory 闸门与信号词正则；assistant 文本截断；复用统一过滤
│   │   │   └── memory.py                     # [MODIFY] 抽取 filter_memory_candidate(kind, content, profile) 供反思与工具共用
│   │   └── skills/
│   │       ├── registry.py                   # [MODIFY] 给非 fixed、非 chitchat 技能白名单加入 remember_memory，保持 chitchat 无工具
│   │       └── prompts/
│   │           └── base.md                   # [MODIFY] 补充长期记忆工具的使用口径（何时调用、何时不调用、写入后如何回复）
│   ├── modules/assistant/
│   │   └── service.py                        # [MODIFY] _finish_turn/chat/chat_stream 透传 intent；_schedule_after_turn/run_after_turn 接收 intent；run_after_turn 中统计用户轮次并调用 should_reflect_memory 闸门；保留摘要与冲突清理逻辑
│   └── tools/
│       ├── memory.py                         # [NEW] memory_tools(session, user_id)：remember_memory 工具，校验 kind/content、复用过滤、upsert_memory、重复判断、返回 JSON
│       └── assistant.py                      # [MODIFY] build_assistant_tools 接入 memory_tools
└── tests/
    ├── test_assistant_memory.py              # [MODIFY] 新增：模型选择（main/fast）、输入截断、闸门信号词/每4轮/跳过规则、过滤函数复用；保持现有记忆与摘要测试
    ├── test_assistant_memory_tool.py         # [NEW] 新增：remember_memory 写入/覆盖/重复、非法 kind、空内容、医疗与冰箱瞬时信息拦截、过敏原冲突拦截、用户隔离、无确认卡直接写入、工具白名单 chitchat 不暴露
    └── test_assistant_intent.py              # [MODIFY] 如涉及 _schedule_after_turn 调用签名或 mock，同步断言并确保意图/黄金集无关改动不回归
```

## 验收标准

- 全量 `pytest -q` 通过（当前基线 156 passed，新增测试后全部通过）。
- 黄金集 `python -m evaluation.run --intent-only` 保持各意图类召回 1.0、写轮 32/32、门禁 PASS。
- 行为验收：

1. 无信号词的普通查询（如“冰箱里有什么临期的”）完成回答后不再触发 `memory.reflect` 模型调用；
2. 含偏好/忌口/目标等信号词的对话立即触发反思，且走主模型 DeepSeek（Langfuse 中不再出现 qwen 的 `memory.reflect`）；
3. 寒暄/拒答/配料表/确认卡中断/空回答不触发反思；
4. 对话中模型可调用 `remember_memory` 立即写入合法长期记忆，违规内容被过滤且不报错中断回答；
5. 记忆按 kind 覆盖与重复检测保持幂等，`chitchat` 仍无任何工具。