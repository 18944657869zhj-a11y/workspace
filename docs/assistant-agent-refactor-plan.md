# 膳识家助手智能体架构评审与意图驱动重构方案

- 范围：`backend/app/agents`（18 个文件，3846 行，含注释）
- 关联：`backend/app/tools/`、`backend/app/modules/assistant/`、`backend/tests/test_assistant_*.py`、`backend/evaluation/`
- 状态：方案已定，代码未动（阶段 0）
- 文档目的：给出可执行的重构方案（问题诊断、目标原则、模块划分、清理范围、流程概览、分阶段实施与验收），供实施阶段直接对照执行
- 行号基准：`3ceacb5`（重构前）；阶段 1 起部分文件行号会随清理偏移，符号名与职责不变

---

## 0. 结论先行

1. **架构病灶不是"规则太多"，而是语义决策被切成 6~7 道硬编码关卡**：路由（规则优先于 BERT/LLM）、写/查分流（`write_action` 正则早于模型）、改写触发（`rewrite.needs_rewrite` 用规则短路）、字段抽取（规则优先，qwen 只补缺）、预取分支（`query_flow` 8 个 if/elif + kitchen 关键词分流）、后置数字核对（`ground_answer` 正则）。主模型实际只剩"在预取事实里润色文本"，qwen 1.5b 被降级成"规则未命中时的补丁"。
2. **同一语义多入口、多源真相**：`_WRITE_FLOWS`、确认句口径、`_ADD_VERBS` 各存在两份；`LOAD_INTENTS` 是死代码；同一句意图判定有 3 个调用位（`turn_intent` 2 处 + `resolve_intent` 1 处），靠 `forced_intent` 的"伪幂等"避免重复跑模型。
3. **过度包装与过度限制并存**：11 个专科各一个 `create_agent` 子图 + `_live_tool` 代理层 + `_GRAPH_CACHE` + `forced_intent` 贯穿 service→runtime→state→route；同时 prompt 里堆满"禁止/只能/不要"（`_TOOL_RULE`、`_FACT_PREFIX`）与硬编码默认值（`people_count=2`、默认晚餐）。
4. **重构方向：意图驱动（Single Intent Pass）**：意图判定只在 `understand` 节点做一次并写入 state（带 `source / confidence / write_hint / degraded`），下游只读不重算；规则退守安全边界与确定性校验（医疗拒答、注入拦截、参数白名单、实时对账、完成态守卫）；`intent` 从"图节点名 + 五处耦合键"收敛为 `SkillSpec` 注册表；8 个专科子图收敛为 1 个 agent（`agent_model` + `agent_tools` 两节点），**基座保留 LangGraph 并减层（定案 A）**。
5. **前提约束**：BERT 与 qwen1.5b 保留且能力不减；医疗拒答、写确认卡（批准/编辑/取消）、提交前实时对账与批量删除补偿保留；对外接口、SSE 协议（delta/interrupt/result/done）、确认卡协议不退化；**流式写轮由"隐藏"改为"缓冲"**（不删该函数）；完成态守卫改用结构化 `committed` 证据，不依赖观测账本。
6. **可观测不靠"看图猜分支"**：新增 TurnLedger 决策账本（每轮一条 JSON，四个写入点）+ step 事件（LangGraph custom stream，补回节点粒度）+ 4 个 span；调试/对拍/回放全部基于账本与黄金集，不靠节点名。

---

## 1. 架构问题诊断（基于代码事实）

### 1.0 现状体量

| 文件 | 行数 | 角色 | 备注 |
| --- | --- | --- | --- |
| `runtime.py` | 629 | 运行时：五入口 + 结果提取 + 数字核对 + 流式隐藏 | 最臃肿 |
| `write_flow.py` | 820 | 写链路：prep→interrupt→resume→commit | `prepare_write` 约 230 行 if/elif |
| `write_extract.py` | 650 | 写字段规则抽取 + 实时目录匹配 | 22 处正则/匹配调用 |
| `memory.py` | 259 | 会话窗口/摘要/长期记忆 | `is_chitchat` 被路由与改写复用 |
| `write_detect.py` | 256 | 写/查判定 + 动作名 | 18 处正则/匹配调用 |
| `orchestrator.py` | 251 | 组图 + 路由 + 文案仓库 + 图缓存 | 一文件四职责 |
| `intent.py` | 219 | 五层意图判定 | 12 个 `re.compile` |
| `catalog.py` | 181 | 11 个专科静态配置 + 工具裁剪 | 每专科重复拼 `_TOOL_RULE` |
| `query_flow.py` | 124 | 8 个 intent 的 if/elif 预取 | `LOAD_INTENTS` 死代码 |
| `rewrite.py` | 107 | 多轮省略改写 | 用 `rule_route` 短路 |
| `recall.py` | 98 | 摘要 + 长期记忆反思 | — |
| `intent_bert.py` | 90 | 本地 BERT 分类（阈值 0.85） | 保留 |
| 其余 7 个 | ~220 | `call_ctx` / `guard` / `specialist` / `state` / `write_const` / `__init__` | — |

### 1.1 规则判定占比与意图驱动失衡

一条用户消息从入口到落库，语义决策点被硬编码夹住的完整链条：

| # | 决策点 | 代码位置 | 现状 | 问题 |
| --- | --- | --- | --- | --- |
| 1 | 改写触发 | `rewrite.needs_rewrite:35-55` | `rule_route(blob)` 命中即跳过改写 | 规则路由与改写策略强耦合，删规则会误伤改写 |
| 2 | 意图判定 | `intent.resolve_intent:183-219` | forced > 硬规则 > BERT(≥0.85) > `rule_route` 优先级链 > `llm_route` | 规则优先级链压过语义；`_hard_route:163-180` 二次挑拣；medical→写流程拉回 if 重复 3 处（`:202-204`、`:209-210`、`:217-218`） |
| 3 | 写/查分流与动作名 | `write_detect.write_action:111-152` | 6 套正则 + 裸食材名规则（`is_bare_ingredient:100-108`） | 模型拿不到"先判写/查"的权力；复合操作被"一回合只产一个主动作"限制 |
| 4 | 草稿纠偏 | `orchestrator.turn_intent:58-89` | `fridge_delete_followup` / 拉回 meals | 路由层叠业务草稿判断 |
| 5 | 字段抽取 | `write_extract.rule_extract:528-590` + `_needs_llm:592-614` | 规则先抽，`_needs_llm` 决定要不要调 qwen | 语义理解被"规则已命中就少调模型"限制 |
| 6 | 预取 | `query_flow.load_intent_facts:58-107` + `_load_kitchen:39-55` | 8 个 intent 的 if/elif；kitchen 按"盲盒/清库存/怎么做/换/早午"关键词分流 | 预取内容与分支写死，模型只能吃给定事实 |
| 7 | 后置核对 | `runtime.ground_answer:266-292` | 回答数字与工具消息比对，对不上追加免责句 | 用正则做数值事实校验，白名单 `{1,2,3,7,10}` 说明它不可靠 |

### 1.2 同一语义多入口（"伪幂等"）

`turn_intent` 有两处调用（`runtime.prepare_run:341`、`orchestrator._route_node:125`），`resolve_intent` 有一处直接调用（`runtime.hide_write_stream:226`）。

当前生产路径三处都传了 `forced`，`resolve_intent:190-191` 的 `if forced and forced in INTENTS: return forced` 会短路，**不重复跑模型**；真实成本是：`prepare_run` 与 `_route_node` 各多一次 `last_write_draft` 的 Redis 读（`turn_intent:74`），`hide_write_stream` 一次 `is_write_turn` 正则。

真正的风险是结构性的：`forced_intent` 靠"上一节点写 state、下一节点回读"维持幂等，一旦漏注（直调 `hide_write_stream`、单测、新增入口）就退化为完整 BERT+LLM 链路；同一口径改动要同步改三处。**重构后这两类入口只剩 `understanding/resolver` 一处，另两处随之消失。**

### 1.3 结构混乱与职责划分

- `runtime.py` 629 行混着：5 个入口函数（`run_assistant:376` / `stream_assistant:431` / `resume_assistant:519` / `resume_assistant_stream:549` / `pending_interrupt:606`）、checkpoint 辅助、结果提取（`last_ai_text:93` / `sources_from_tools:109` / `result_payload:242`）、数字核对（`ground_answer:266`）、流式隐藏（`hide_write_stream:215`）、完成态守卫（`claimed_write_without_commit:231`）。
- `orchestrator.py` 251 行同时是：组图（`build_assistant_graph:204-251`）、路由节点（`_route_node:117-143`）、文案仓库（`_REFUSE_TEXT:32-35` / `_LABEL_TEXT:37-40` / `_NO_PENDING_TEXT:42`）、图缓存（`_GRAPH_CACHE:46` + `_cache_key:198`）、工具代理（`_live_tool:92-114`）。
- `write_flow.py` 820 行：`prepare_write:288-515` 约 230 行按 action 的 if/elif 分发；`run_write:705-802` 约 100 行串起缓存→准备→interrupt→resume→决策→提交；`_commit_fridge_delete:593-673` 约 80 行批量删除 + 补偿；参数白名单在 `validate_write_args:86-128` 与 `_tool_args:676-702` **两套重复维护**；`write_flow` 以私有名跨模块导入 `write_extract` 12 个符号（`_LOCATIONS`、`_MEAL_EN`、`_PROFILE_LISTS`、`_PROFILE_SCALARS`、`_clean_add_name`、`_fridge_delete_state`、`_llm_extract`、`_merge_extract`、`_named_fridge_items`、`_needs_llm`、`_parse_day`、`_parse_expiry`、`_parse_meal_type`）。
- 局部 import 散落：`orchestrator.py:122 import asyncio`、`runtime.py:282 import re`（`ground_answer` 内）、各处 `from app.agents.call_ctx import ...` 函数内导入。

### 1.4 重复与不一致（可直接列清单）

| 项 | 位置 A | 位置 B | 影响 |
| --- | --- | --- | --- |
| 死代码 | `query_flow.py:17-26 LOAD_INTENTS` | `catalog.SpecialistSpec.needs_load` | 无引用，两份清单会漂移 |
| 写流程集合 | `intent.py:93 _WRITE_FLOWS` | `write_detect.py:54 _WRITE_FLOWS` | 语义相同、各写一份 |
| 确认句口径 | `intent.py:91 _ACK`（确定/确认/好的/是的/可以/行） | `write_detect.py:155-158 is_ack_confirmation`（多 嗯/ok/OK/嗯嗯） | 同义不同口径，修一处漏一处 |
| 添加动词 | `write_detect.py:22 _ADD_VERBS` | `write_extract.py:12` 私有导入 | 私有符号跨模块依赖 |
| 医疗拉回 | `intent.py:202-204 / 209-210 / 217-218` | — | 同一 if 写 3 次 |
| 意图耦合 | `intent` 字符串同时是 `Literal`、`INTENTS`、`SPECIALISTS` 键、图节点名、`tools_for` 键、`query_flow` 分支键、prompt 索引 | — | 新增专科要改 6 处 |

### 1.5 过度包装

- 23 个图节点：`route`、`write_gate`、`write`、`write_no_pending` + 9 个 `create_agent` 专科子图 + 2 个固定文案专科（label/refuse）+ 8 个 `load_*` 预取节点。其中 label/refuse 是固定文案，不调模型也占节点。
- `_live_tool:92-114` 代理层 + `_GRAPH_CACHE:46`：图按 saver id 缓存，但模板工具不持有用户会话，于是工具调用时才从 `current_tools()` 找同名同守卫版本（名字 + `guarded` 标记双重匹配）。这是用一层机制给"缓存已编译图"买单。
- `forced_intent` 贯穿 `service → runtime → state → route`：API 字段存在（`schemas.py:14` 声明 `intent`，`router.py:45/74` 透传），前端 `api.js:361` 导出 `askAssistant(message, intent=null, ...)` 但全仓无调用点。
- `write_handled` 状态位（`state.py:24`）、`hide_write_stream` 的隐藏开关、`prepare_run` 里先判一次意图再灌 `forced_intent` 的三段式，都是为"节点结构与模型自由生成冲突"打的补丁。

### 1.6 过度限制（对模型能力的抑制）

| 限制 | 位置 | 后果 |
| --- | --- | --- |
| "当前真实数据是起点，不是唯一来源" + "不要声称已经改好" 每专科重复拼接 | `catalog.py:11-17 _TOOL_RULE` | 重复指令稀释注意力；同一纪律写 8 遍 |
| "回答只能依据这些数字和事实，禁止改写或补造" | `query_flow.py:30 _FACT_PREFIX` | 预取失败时模型也只能照空事实说话 |
| kitchen 预取硬编码 `people_count=2`、默认晚餐 | `query_flow.py:52-55` | 用户明说 3 人/次日午餐也会先给错误默认 |
| 写判定提示词"不要参考更早的对话" | `write_detect.py:203-215 _classify_prompt` | 多轮承接（"就那个"）靠规则兜，模型被禁止用上下文 |
| meal_plan 强制 preview→save 两段式；apply_replace 必须先有已保存方案 | `write_flow.py:475-512` | 模型不能自主决定澄清或一步到位 |
| 一回合只产一个主动作（"删掉再加"被拆轮） | `write_detect.py:114-125` | 复合请求只能反复确认 |
| 配料表在对话里不给工具，只固定引导拍照 | `intent.py:62 _LABEL` + `orchestrator.py:37-40` | 能力边界合理，但由正则承担，误伤正常"成分"表述 |

### 1.7 观测缺失

- 规则分支命中与否无日志：`rule_route` 返回命中值，但不记录"哪条正则、第几个优先级"。
- `resolve_intent` 只返回意图字符串，不返回 `source / confidence / reason`（BERT 的 `predict_intent` 返回了 `source`，但被 `resolve_intent` 丢掉）。
- `_audit_write:131-140` 只记提交（`write_commit user= session= tool= args=`）。
- `result.meta` 只透出 `refused / cached / count`（`runtime.sources_from_tools:129-132`）。
- 没有 step 级事件，无法从流式侧看到"判定 → 预取 → 工具 → 卡片"的经过。

### 1.8 被结构遮住的守卫漏洞（新架构必须一并改）

- `guard_write` 返回的字符串会被 LangChain 包装成 `ToolMessage(name ∈ WRITE_TOOLS)`。
- `claimed_write_without_commit:231-239` 的提交证据只检查"存在 `name ∈ WRITE_TOOLS` 的 ToolMessage"。
- 取消确认走 `_halt`（`write_flow.py:550-552`，只产 AIMessage，无 ToolMessage），但包装层仍会为这次工具调用生成同名 ToolMessage → 若模型接着说"已帮你删除"，守卫会把它当已提交放行。
- 现状因写意图被 `write_gate` 强送确定性 `write` 节点、模型不走 guarded 路径而未暴露；新架构让模型直接调 guarded 工具，这条路径变为主路径，必须在 3a 阶段改证据口径（结构化 `committed`）。

---

## 2. 重构目标与原则

**目标**

1. 语义决策只判定一次并贯穿全链路（Single Intent Pass）；
2. 规则退守安全边界与确定性校验，业务语义交还模型（BERT 与 qwen 保留）；
3. 模块单一职责，新增能力只改一处注册表；
4. 清理重复/死代码/私有跨界；
5. 对外接口、SSE 协议、确认卡协议与既有测试行为不退化；
6. 每个语义决策可追溯（账本 + step + span）。

**原则**

1. **一次判定（Single Intent Pass）**：`IntentDecision{intent, source, confidence, write_hint, needs_rewrite, degraded}` 由 `understand` 节点产出并写入 state；`resolve_intent` 只允许存在于 `understanding/resolver` 一处，下游只读不重算。
2. **规则只做边界与校验**：医疗拒答、注入拦截、无卡确认句兜底、参数白名单、提交前实时对账、完成态守卫保留为确定性规则；其余交给模型。
3. **注册表替代枚举**：一个 `SkillSpec(intent, skill_file, tool_names, prefetch, fixed_response)` 驱动 prompt、工具白名单、预取与固定响应；新增专科 = 新增一条声明 + 一个 md 文件。
4. **小内核**：编排层只保留状态机 + 安全闸门 + 事件流；业务能力以工具 + skill 声明。
5. **模型分层不变能力**：BERT 作低延迟先验证据（阈值 0.85 与降级逻辑不变），qwen1.5b 继续承担改写/分类/写判定/字段抽取；只是不再被规则优先级链压制。
6. **DRY/KISS**：一套 `WRITE_FLOWS`、一套确认句口径、一套参数契约、一份共享提示片段。
7. **决策必须落账**：每个语义/兜底分支都要留下 `source` 与 `degraded` 标记，禁止静默回退。
8. **守卫不依赖观测**：完成态守卫只看工具返回的结构化提交标记，不读账本、不看模型自述。

---

## 3. 目标模块划分与职责

### 3.1 目录与模块

```
backend/app/agents/
├── kernel/                     # 小内核：状态机、上下文、事件
│   ├── state.py                # [MOVE] AssistantState 精简（去掉 forced_intent）
│   ├── context.py              # [MOVE] call_ctx.py：ContextVar 绑定本轮 tools/state
│   ├── graph.py                # [SPLIT] 只留组图：understand → safety_gate → agent_model ⇄ agent_tools → END
│   ├── runtime.py              # [SPLIT] 五入口 + SSE 事件协议 + checkpoint 续跑
│   ├── streams.py              # [NEW] buffer_write_turn(decision, text) + 可见文本筛选（原 hide_write_stream 改造）
│   └── result.py               # [NEW] 结果提取 + 完成态守卫（原 runtime 的 last_ai_text/sources/result_payload/claimed_write）
├── understanding/              # 意图理解层：唯一语义判定入口
│   ├── boundary.py             # [NEW] 医疗拒答/配料表/空消息硬边界（迁 intent._MEDICAL/_LABEL）
│   ├── intent_bert.py          # [KEEP] 低延迟先验，命中即用、低置信度下传
│   ├── classify.py             # [MOVE] intent.llm_route + RouteResult 结构化分类
│   ├── resolver.py             # [NEW] resolve_turn()：边界→BERT→qwen 分类→主模型兜底；含会话黏性与写草稿上下文
│   └── rewrite.py              # [REFACTOR] 去 rule_route 短路，改用 resolver 的 needs_rewrite/指代信号
├── skills/                     # 能力注册表（替代 catalog + query_flow 硬编码）
│   ├── registry.py             # [NEW] SkillSpec 清单
│   ├── loader.py               # [NEW] prompt_builder：base 片段 + 专科 skill + profile/记忆块
│   ├── prompts/                # [NEW] base.md（原 _TOOL_RULE 的单一来源）+ <intent>.md × 8
│   └── prefetch.py             # [REFACTOR] query_flow：声明式预取表（工具名 + 默认参数），删关键词分流
├── writes/                     # 写链路：确认卡 + 对账 + 提交
│   ├── contract.py             # [NEW] WRITE_TOOLS/WRITE_LABELS/WRITE_FLOWS/ARG_SCHEMAS 单一来源
│   ├── policy.py               # [REFACTOR] write_detect：保留 is_ack_confirmation / is_write_turn，去业务词动作表
│   ├── extract.py              # [KEEP] write_extract：公开符号化，去私有跨模块导入
│   ├── prepare.py              # [SPLIT] prepare_write 拆为准备器 + handlers/{fridge,meal,profile,plan,nutrition}.py
│   ├── commit.py               # [SPLIT] run_write + _commit_fridge_delete + 审计 + 批量补偿
│   └── messages.py             # [NEW] _ASK / _SUCCESS_OK 文案表
├── safety/
│   ├── guard.py                # [KEEP] 注入拦截
│   └── verifier.py             # [MOVE] ground_answer 数字核验（加显式开关）+ 固定拒答/引导文案
├── observability/              # 可观测与调试（只产出观测，不参与决策）
│   ├── ledger.py               # [NEW] TurnLedger：一次 turn 一条结构化账本
│   ├── events.py               # [NEW] step 事件 + stream writer 封装（debug 开关，默认 no-op）
│   └── spans.py                # [NEW] observe_span 封装：understand / prefetch / tool / card
└── memory/                     # memory.py、recall.py 原样保留，is_chitchat 降级为纯文本工具
```

### 3.2 职责边界（一句话规则）

| 模块 | 一句话职责 | 禁止 |
| --- | --- | --- |
| `kernel` | 编排与 I/O：组图、跑图、事件流、checkpoint 续跑 | 不做语义判定、不写业务规则 |
| `understanding` | 只产 `IntentDecision`，不调业务工具 | 不执行查询/写入；不依赖 `writes`/`skills` 的实现细节 |
| `skills` | 只声明不执行：注册表、prompt 组装、预取表 | 不建图、不判断意图 |
| `writes` | 只处理写准备/确认/提交/对账/补偿 | 不决定意图、不回写路由 |
| `safety` | 拦截与固定响应：注入、医疗、数字核验 | 不参与业务语义 |
| `observability` | 只记录不决策、不改变出参、异常吞掉 | 不能作为守卫或路由的输入 |
| `memory` | 上下文打包与摘要，不得被路由侧当作决策依据 | — |

约束保持：`tests/test_import_boundaries.py` 要求 `agents/*` 不得 import `app.modules.*`，新模块同样遵守。

### 3.3 `intent` 解耦前后对照

| 维度 | 现在 | 重构后 |
| --- | --- | --- |
| 名字 | `Literal` + `INTENTS` + `SPECIALISTS` + 图节点名 + `tools_for` + `query_flow` 分支 | `SkillSpec.intent` 一个键 |
| 新增专科 | 改 6 处 | 加 1 条 `SkillSpec` + 1 个 `prompts/<intent>.md` |
| 工具权限 | 组图期按子图裁剪 + `_live_tool` 代理 | `agent_model` 按 `decision` 现取 `current_tools()` 白名单 |
| 预取 | if/elif 硬编码 | `SkillSpec.prefetch` 声明（工具名 + 默认参数） |
| 固定响应 | `_label_node` / `_refuse_node` 两个图节点 | `SkillSpec.fixed_response`，走 `safety` 响应表，不建节点 |

---

## 4. 单 agent 节点实现写法（阶段 3 落地前提）

`create_agent` 在构造时就把 tools 绑到模型上，图只编译一次会拿到上一用户会话的 tools —— 这正是 `_live_tool` 存在的原因。要真正删 `_live_tool`，节点必须自己组装，且**仍在 LangGraph 内**（不换基座）：

```
understand → safety_gate（固定响应 / 放行）→ agent_model ⇄ agent_tools → END
```

- **`agent_model` 节点**：从 `current_state()` 取 `decision` → 按 `SkillSpec` 与 `current_tools()` 算出本轮工具集 → `llm.bind_tools(tools).ainvoke(...)`，写回含 `tool_calls` 的 AIMessage。
- **`agent_tools` 节点**：**入口第一件事硬性为 `bind_call(state=dict(state), tools=current_tools())`**（刷新本轮 state，此时已退出 `agent_model` 的上下文，不能指望 ContextVar 还指向最新状态）；随后逐个执行 `tool_call`，产出 `ToolMessage`（含 `tool_call_id`、`name`、错误捕获，支持并行 tool_calls）。
- **复刻 `ToolNode` 语义**：`ToolMessage` 生成、`tool_call_id` 对应、工具异常转为错误 `ToolMessage` 而非中断节点。
- **`guard_write` 的 `InjectedState`**：自研 tools 节点不做注入，直接**删掉该依赖**（`guard_write` 内部本来就有 `current_state()` 兜底，等价）；这条写进清理表。
- **条件边**：`agent_model` 无 `tool_calls` → END；有 → `agent_tools` → 回 `agent_model`。轮次上限写进配置，在账本 `agent.rounds` 记录。
- **缓存**：`_live_tool` 删除；`_GRAPH_CACHE` 退化为"按 saver 复用已编译图"（不再因用户工具而失效）。

---

## 5. 冗余代码清理范围

### 5.1 明细表

| 处理 | 位置 | 说明 |
| --- | --- | --- |
| 直接删除 | `query_flow.py:17-26 LOAD_INTENTS` | 无引用死代码，与 `catalog.needs_load` 重复 |
| 直接删除 | `intent.py:64-88` 业务词正则、`intent.py:96-135 rule_route` 优先级链、`intent.py:163-180 _hard_route` | 语义路由交 resolver；仅保留 `_MEDICAL`（`:58`）、`_LABEL`（`:62`）迁入 `boundary.py` |
| 合并后删除 | `intent.py:91 _ACK` + `write_detect.py:155-158 is_ack_confirmation` | 统一为 `writes/policy.is_ack_confirmation`，口径取超集（含 嗯/ok/嗯嗯） |
| 合并后删除 | `intent.py:93` 与 `write_detect.py:54` 两份 `_WRITE_FLOWS` | 收编 `writes/contract.WRITE_FLOWS` |
| 合并后删除 | `write_detect.py:22 _ADD_VERBS` | 抽入 `writes/contract` 词表，消除 `write_extract.py:12` 的私有跨模块导入 |
| 收敛重复分支 | `intent.py:202-204 / 209-210 / 217-218` | 三处"医疗误报拉回 previous"合并为一处后处理 |
| 降级为兜底 | `write_detect.write_action:111-152` | 不再决定写/查；写动作由模型调 guarded 工具；`is_write_turn:161-164` 只作流式缓冲的 OR 兜底 |
| 降级为兜底 | `query_flow._load_kitchen:39-55` | 删关键词分流与硬编码默认值（`people_count=2`、默认晚餐），场景细分由模型补调工具 |
| **改名保留** | `runtime.hide_write_stream:215-228` → `kernel/streams.buffer_write_turn(decision, text)` | 不删。行为由 **drop 改 buffer**；签名去掉 `packed_messages` 与 `forced_intent`，改为读 `decision`；触发 = `decision.write_hint` 非空 **OR** `is_write_turn(decision.intent, text)`；内部不再调 `resolve_intent`（第三个入口随之消失） |
| 直接删除 | `runtime.prepare_run:341-347` 的 `turn_intent` 预判 | 交由 `understand` 节点判定一次；`prepare_run` 不再调判定、不再往 `forced_intent` 写值 |
| 合并后删除 | `write_flow.validate_write_args:86-128` 与 `write_flow._tool_args:676-702` | 合并为 `writes/contract.ARG_SCHEMAS` |
| **保留但重构** | `runtime.claimed_write_without_commit:231-239` | 证据改为 `ToolMessage.name ∈ WRITE_TOOLS` **且** content 解析出 `committed`；不读账本 |
| **保留但重构** | `write_flow.invoke_guarded_write:805-819` | 现状是倒序取最后一条非空文案（`_done` 的 AIMessage）；改为原样透传 JSON：`{"committed": true, "name":..., "result":...}` / `{"committed": false, "message": "已取消这项修改。"}` |
| 保留但加标记 | `write_flow._done:582-590` | `ToolMessage` 结果体与返回 JSON 都带 `committed: true`；`_halt:550-552` 路径 `committed: false` |
| 保留但加观测 | `write_flow._audit_write:131-140` | 保留 `write_commit` 日志形态，接入 TurnLedger 的 `commit` 段 |
| 保留但重构 | `runtime.ground_answer:266-292` | 迁 `safety/verifier.py`，加显式开关，行为默认不变 |
| 保留但重构 | `orchestrator._GRAPH_CACHE:46/198-201/249-250`、`_live_tool:92-114` | 按第 4 节写法后删除 `_live_tool`，缓存退化为 saver 维度 |
| 直接删除 | `orchestrator` 固定文案 `:32-42`、`_no_pending_node:146-153`、`_refuse_node:178-185`、`_label_node:188-195` | 迁 `safety` 响应表 + `SkillSpec.fixed_response` |
| 直接删除 | `runtime.py:282`、`orchestrator.py:122`、函数内 `from app.agents.call_ctx import ...` | 上移模块顶部 |
| 标记废弃 | `state.py:22 forced_intent` 及 service→runtime 透传 | API 字段契约保留（`schemas.py:14`、`router.py:45/74`），内部不再决定路由；阶段 4 再定是否彻底移除 |
| 删除依赖 | `tools/common.py:74 guard_write` 的 `InjectedState` 形参 | 自研 tools 节点不注入；由 `current_state()` 承担 |
| 保留 | `memory.py`、`recall.py`、`guard.py`、`intent_bert.py`、`write_extract.py`、确认/决策/校验/补偿逻辑 | 仅移位或公开符号，行为不变 |

### 5.2 分类汇总

- **直接删**（代码消失）：`LOAD_INTENTS`、`rule_route`/`_hard_route`/业务词正则、`prepare_run` 判定入口、`_live_tool`、orchestrator 固定文案与局部 import、`hide_write_stream` 中的 `resolve_intent` 调用。
- **合并后删**（合并为单一来源）：`_ACK`/`is_ack_confirmation`、两份 `_WRITE_FLOWS`、`_ADD_VERBS`、`validate_write_args` + `_tool_args` → `ARG_SCHEMAS`。
- **降级为兜底**：`write_action`（只剩 `is_write_turn` 供流式用）、`_load_kitchen` 关键词分流。
- **保留但重构**：`claimed_write_without_commit`、`invoke_guarded_write`、`_done`、`ground_answer`、`_audit_write`、`_GRAPH_CACHE`、`buffer_write_turn`（由 `hide_write_stream` 改造）、`guard_write` 去 `InjectedState`。

---

## 6. 测试契约分类（阶段 1.5 前置门禁）

先出表、后改代码：把 7 个助手测试文件里的断言拆成「产品契约（不许改，可加不可减）」与「规则实现快照（允许随重构改写）」；**未出表不进入阶段 2**。

| 测试文件 | 产品契约（必须保持绿） | 规则快照（可改） |
| --- | --- | --- |
| `test_assistant_intent.py` | `forced_intent` 优先级（`:31-32`）、`previous_workflow` 形参可用（`:35-37`）、确认句/质疑句粘住原写流程的行为（`:40-49`） | `rule_route` 22 行断言（`:6-29`）→ 20+ 条先人工过成两栏表（见下），"意图"进黄金集，"规则怪癖"只留记录 |
| `test_assistant_write.py` | 确认卡准备/校验/提交/补偿、批量删除、编辑参数重校验、`_ASK` 追问 | `write_action` / `is_bare_ingredient` 正则断言 |
| `test_assistant_hitl.py` | interrupt 卡片协议、approve/edit/reject、`_normalize_decisions`、meal_plan 强制 edit | 无 |
| `test_assistant_guard.py` | 注入拦截 | 无 |
| `test_assistant_memory.py` | 窗口/摘要/记忆过滤、`pack_model_messages` 结构 | `is_chitchat` 具体词表 |
| `test_assistant_rewrite.py` | 不改账本原文、不添加新要求、失败回落原话 | `needs_rewrite` 触发用例 |
| `test_assistant_graph_helpers.py` | `last_ai_text` / `visible_stream_text` / `sources_from_tools` 语义（`:14-35`） | `test_build_graph_adds_create_agent_as_nodes`（`:38-66`，节点名 + `again is g`）→ 阶段 3b 改写为"新节点结构 + 同 saver 复用" |

`rule_route` 断言两栏表（人工过一遍，**怪癖不进黄金集**）：

| 示例断言 | 归类 | 理由 |
| --- | --- | --- |
| `把黄瓜的到期日改成明天 → fridge_status` | 意图（进黄金集） | 语义完整，模型应能判对 |
| `把忌口里的香菜去掉 → profile` | 意图（进黄金集） | 领域词明确 |
| `你好 / 谢谢 → chitchat` | 意图（进黄金集） | 产品行为 |
| `帮我把这个物品加进去 → fridge_status` | 规则怪癖（不进） | 无对象靠动词命中，上下文依赖 |
| `今天吃了多少 → meals` | 规则怪癖（不进） | 与 `_NUTRITION` 的优先级产物，产品口径待定 |
| `确定 → fridge_status (previous)` | 产品契约 | 由阶段 2 resolver 的 sticky 行为承接，放契约测试 |

**黄金集扩充**：`evaluation/datasets/assistant_intent.jsonl` 现为 909 字节、14 行，按意图分层扩到每类 ≥10 条（百条级），每行标注 `intent`、`is_write_turn`、可接受混淆白名单；`evaluation/run.py:83` 的 `threshold = 0.8 if args.intent_only else 0.5` 改为按意图类可配置（缺省值保留）；`eval_intent:28-40` 改为走 `resolve_turn` 并覆盖 `previous_workflow` 与草稿上下文（现在 `:32` 直接调 `resolve_intent(utterance)`，与真实 turn 链路不同构）。

---

## 7. 参考框架可借鉴点与适配

| 框架 | 架构要点 | 可借鉴点 | 本项目适配 | 不照搬 |
| --- | --- | --- | --- | --- |
| **dsh**（DeepSeek Harness，MIT，Cordis 驱动，"一切皆插件"） | 模型适配器、工具注册表、会话日志、沙箱、审批、agent loop 本身都是可替换插件，无特权核心 | ① 工具注册表 + 审批作为可插拔能力；② 会话日志一等公民；③ 一切能力可装配 | `SkillSpec` 注册表 + `guard_write` 审批钩子 + 现有 MySQL 账本/Redis 窗口/checkpoint 三类日志；`observability.ledger` 作为会话日志的决策层 | Cordis 运行时、沙箱、命令执行、文件系统工具 |
| **Hermes Agent**（Nous Research，MIT，持久 agent） | 分层：UI/网关 → 核心对话循环（turn_context / prompt_builder / context_compressor）→ 能力层工具注册与 MCP → 记忆与技能（经验沉淀为可复用 skill）→ 学习闭环/调度 | ① turn_context 与 prompt_builder 的分层；② 技能是"程序性记忆"，可复用可演化；③ 上下文压缩独立成层 | `skills/prompts/*.md` 承载专科提示与工具纪律，由 `loader` 拼装；上下文压缩复用现有 `memory.py`（`window_messages` + `summarize_session`），不新造处理器；技能只做静态声明，不引入自动沉淀 | 多平台网关、定时任务、并行子代理、MCP、自动技能改写 |
| **pi**（pi-mono / earendil-works/pi，MIT，极简终端 agent） | 小内核；4 个默认工具；包拆分 pi-ai(模型适配) / pi-agent-core(loop、工具执行、事件流) / pi-tui / pi-coding-agent；系统提示短（约 2~3k token）；会话树支持分支恢复；计划模式/子agent/审批门禁由扩展组装 | ① 小内核 + 扩展而非内置；② 短系统提示；③ 模型适配、执行循环、会话管理、界面各自可变化；④ 会话恢复独立 | 8 个专科子图收敛为 1 个 agent（`agent_model` + `agent_tools` 两节点）；`_TOOL_RULE` 合并为 `base.md` 一份；压缩 `_FACT_PREFIX` 限制性措辞；会话分支能力由 checkpointer thread 满足 | TUI、四工具约定、会话树数据模型、扩展包体系 |

---

## 8. 编排基座选型：采用 A「保留 LangGraph 并减层」

**决策：保留 LangGraph（StateGraph + checkpointer + interrupt），不做自研 loop 替换。** 收编方式为"减层"：8 个专科子图 + 8 个 `load_*` 节点 + 4 个控制节点（共 23 个节点）收敛为约 5 个——`understand`、`safety_gate`、`agent_model`、`agent_tools`（循环边）、固定响应出口。

| 维度 | A 保留 LangGraph 并减层（**采用**） | B 轻量自研 loop（不采用） |
| --- | --- | --- |
| 改造面 | 迁文件、拆函数，3846 行预计降到约 2500 行 | 重写 runtime 629 行，新建 loop + pending 状态存储与恢复，估新增 1200+ 行 |
| HITL / 确认卡 | 原样复用 `interrupt`、`Command(resume)` 与现有 HITL 测试 | 需自建 pending 状态机；改造 `service._normalize_decisions` 与 meal_plan 强制 edit 逻辑 |
| 流式 / SSE | `astream(stream_mode=["messages","values"], subgraphs=True, version="v2")` 协议不变；messages 事件的 `metadata["langgraph_node"]` 可作缓冲时机判定 | 需重写事件流、去重与子图过滤 |
| checkpoint 兼容 | 线程 id 与状态结构兼容，旧会话可续跑 | 需迁移或双写 |
| 可观测性 | 保留 Langfuse 回调、checkpointer 状态历史与 stream 模式；step 事件走 custom stream writer | 观测全部自建 |
| 模型自主性 | 收敛后意图直达工具层，接近小内核效果 | 更彻底，但收益边际递减 |
| 回归风险 | 7 个助手测试文件先过第 6 节分类再作门禁 | 大部分测试需重写 |
| 结论 | **采用** | 仅在极端性能/可维护性证据出现时再单独评估 |

---

## 9. 重构后整体流程

### 9.1 端到端时序

```mermaid
flowchart TD
    U[用户消息] --> G[safety.guard 注入拦截]
    G --> P[memory 打包窗口/摘要/记忆 + rewrite qwen 改写]
    P --> UN[understand 节点：一次意图判定]
    UN --> DEC{理解链路}
    DEC -->|硬边界 医疗/配料表/空消息| B[boundary 判定]
    DEC -->|BERT 高置信先验| I[IntentDecision 写入 state]
    DEC -->|BERT 低置信 qwen 分类| I
    DEC -->|qwen 不可用 主模型兜底| I
    B --> S[固定响应 safety.responses]
    I --> M[agent_model：按 decision 取 skill 与工具白名单]
    M <--> T[agent_tools：入口 bind_call 刷新 state 后执行]
    T -->|只读工具| PF[声明式预取 / 模型补查]
    PF --> R[result：结果提取 + 完成态守卫 + 数值核验]
    T -->|guarded 写工具| W[writes.prepare 生成确认卡]
    W -->|interrupt| C[用户确认 / 编辑 / 取消]
    C -->|Command resume| CM[writes.commit：参数校验 + 实时对账 + 落库 + 审计]
    CM --> R
    R --> F[service._finish_turn 落库/缓存/异步摘要与记忆]
    UN -.决策账本.-> L[(observability：TurnLedger / step / spans)]
    M -.-> L
    T -.-> L
    W -.-> L
    CM -.-> L
```

要点：

1. `understand` 只产 `IntentDecision` 写 state，不调工具；固定响应（医疗拒答/配料表引导/无卡确认句）走 `safety_gate`，不建专科节点。
2. 业务意图交 `agent_model`：`llm.bind_tools(tools)` 的工具集 = `SkillSpec.tool_names` ∩ `current_tools()`；读写分流由模型决定调用哪个工具，写工具只能是 `guard_write` 生成的同名 guarded 工具。
3. 取消确认语义保持：`reject` → `_halt`（`committed: false`）→ 答案替换，不落库。

### 9.2 流式缓冲时机（阶段 3 实现前提）

`hide_write_stream` 现在在 `astream` 之前调用；新架构下 understand 还没跑，`decision.write_hint` 此刻不存在。若按字面"读 state 里的 decision"，只能退化成"整轮默认缓冲，等 understand 出来再 flush"——查询轮也要多等一次完整决策 + 预取，缓冲范围的收益会被抵消。正确写法分两段：

1. **缓冲从 agent 节点首字之前才开始判定**，不在流启动时判定。`stream_mode=["messages","values"]` 的 messages 事件带 `metadata["langgraph_node"]`，据此区分 understand/prefetch（不产正文）与 agent（产正文）。
2. understand 结束会先推一条父图 `values`，从中取 `decision.write_hint` 与 `decision.intent`；此时 agent 尚未产出任何 delta，所以"flush 或继续缓冲"都是瞬时的，用户感知不到延迟。
3. **触发条件**：`decision.write_hint` 非空 **OR** `is_write_turn(decision.intent, text)`；**不再重新 `resolve_intent`**（第三个入口在此消失）。
4. **缓冲语义**：该轮 LLM 结束后若产出 guarded `tool_call` → 丢弃缓冲只发卡；否则 flush 全部文本。
5. **漏口**：`write_hint` 为空却真的发生 guarded `tool_call` 时，本轮没有缓冲，正文已经流出；不补流式，由守卫替换答案 + 账本 `guard.prelude_leaked=1` 计量。

`buffer_write_turn` 签名从 `(packed_messages, *, forced_intent, previous_workflow, active_workflow)` 变为 `(decision, text)` 纯函数，不再依赖 `packed_messages` 与 `forced_intent`。

---

## 10. 分阶段实施与验收

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| **0（本轮）** | 仅落盘本方案文档 | 代码零改动；文档中路径、符号、行号与当前代码一致 |
| **1 无行为变更清理** | `writes/contract` 合并常量（`_WRITE_FLOWS`、确认句口径、`_ADD_VERBS`）；删 `LOAD_INTENTS`；固定文案迁 `safety`；`write_extract` 私有符号公开化；接入 TurnLedger 骨架（`source` 字段） | `test_assistant_*` 全绿；diff 仅移动/重命名；账本字段与搬迁前等价（仅新增 `source`） |
| **1.5 测试契约分类** | 按第 6 节出表；`rule_route` 断言过成"意图 / 规则怪癖"两栏；黄金集按意图分层扩到每类 ≥10 条（百条级），每行带 `is_write_turn`；`evaluation/run.py:83` 阈值改为按意图类可配置；eval 改走 `resolve_turn` 并覆盖 `previous_workflow`/草稿上下文 | 分类表落盘；扩后黄金集跑旧实现得基线（每类召回 + 混淆矩阵 + 可接受混淆白名单）；本阶段不改产品代码 |
| **2 意图层收口** | 新增 `understanding/resolver.resolve_turn`（边界→BERT→qwen→主模型兜底），合并三处重复判定，删规则优先级链，`rewrite` 去短路，deprecate `forced_intent`；账本接 understand 段；step 接 understand/prefetch | 契约测试全绿；`resolve_turn` 调用次数 == 1 且 `decision.source` 非空；所有兜底路径带 `degraded`；黄金集**按类召回达标 + 安全类召回 1.0 + 写轮召回 100%**（标为写轮的样本必须产出确认卡，或 `card=null` 且追问文案出自 `writes/messages._ASK`）；混淆矩阵除白名单外无新增不可接受混淆（`refuse→*` 任一即失败） |
| **3a 缓冲改造（流式协议层）** | 新增 `kernel/streams.buffer_write_turn(decision, text)`：读 `decision` + `write_hint` OR `is_write_turn(decision.intent, text)`，drop→buffer；runtime 按第 9.2 节的 `langgraph_node`/`values` 时机接线；`_done` 与 `invoke_guarded_write` 透传含 `committed` 的 JSON；`claimed_write_without_commit` 改证据口径 | 契约 + 流式断言：写轮不向客户端泄露写前文案；取消后"已删除"类文案被守卫替换；`guard.prelude_leaked` 指标可读；HITL 全量回归 |
| **3b 单节点收敛与注册表（A 方案落地）** | 按第 4 节写 `agent_model`/`agent_tools` 替换 `create_agent` 子图，`agent_tools` 入口 `bind_call` 硬性前置；`guard_write` 删 `InjectedState`；删 `_live_tool`；`catalog`→`skills` 注册表、prompts 外置、声明式预取、`write_action` 拆 handlers、删 `prepare_run` 判定入口与 `hide_write_stream` 第三个入口；保留旧图构建函数作回滚开关（配置项切换） | 契约测试全绿；**对拍三段式**：① 安全类零差异（医疗拒答、注入拦截、确认卡类型、取消/编辑路径、`refused` 标记）② 业务类差异逐条附 `source` 解释，无 `source` 的差异判失败 ③ 黄金集门禁通过（按类召回 + 安全 1.0 + 写轮 100% + 混淆白名单）；step 事件 ≥ 原节点可见步骤；账本序列化抛错不影响回答；`agent.rounds` 上限生效 |
| **4 清理与观测定型（可选）** | 删除 `forced_intent` 兼容形参；固化意图判定次数/延迟/工具命中率/`prelude_leaked` 指标；灰度开关下线；单节点并发行为复核 | 单独评审 |

**提交与回滚单元**：3a 与 3b 为**两批独立 commit、同批上线**。3a 是流式协议层改动（缓冲改造），3b 是删旧入口/换节点结构（纯删 + 结构）；功能上必须同批（否则 `buffer_write_turn` 拿不到 `decision`），但回滚单元分开，便于定位问题出在流式还是结构。

**必测项（全程门禁，不随阶段滚动）**

- 并发 `bind_call` 串号：两用户并发跑图，各自工具表与 db session 不串；
- 取消确认后"已删除"类文案不得通过（守卫触发 + 账本 `guard.claimed_without_commit=true` 镜像）；
- 账本序列化抛错不影响回答（观测异常注入测试）；
- 写轮缓冲丢弃后前端不得收到任何写前文案；`prelude_leaked` 无论 0 或 >0 都必须在账本可见。

---

## 11. 可观测与调试

原则：规则命中与模型决策都不再"隐身"，每个 turn 一条可检索账本；收敛节点造成的粒度损失用显式 step 事件补回；所有观测默认关闭或空跑。

### 11.1 决策账本（TurnLedger）

每轮一条结构化 JSON，替代"按图节点名猜分支"：

| 段 | 字段 | 说明 |
| --- | --- | --- |
| 头 | `trace_id / user_id / session_id / turn / ms.total` | 与 Langfuse trace 对齐，便于串查 |
| 闸门 | `boundary{inject, medical, label}` | 命中的确定性边界（现为隐藏正则） |
| 改写 | `rewrite{changed, ms}` | qwen 改写是否生效 |
| 意图 | `intent{value, source, confidence, reason, needs_rewrite, write_hint}` | `source ∈ bert / qwen / llm / forced / sticky(草稿黏性)`，必填 |
| 降级 | `degraded{flag, detail}` | BERT 缺失、qwen 失败回落 chitchat、`classify_write` 异常降级均标 true，禁止静默 |
| 技能 | `skills{name, tools[]}` | 本轮 skill 与工具白名单，便于定位权限裁剪 |
| 预取 | `prefetch{tools[], ok, ms}` | 声明式预取结果 |
| 代理 | `agent{rounds, tool_calls[], ms}` | 单节点多轮工具调用的真实序列 |
| 卡片 | `card{name, rows, keys}` 或 `null` | 是否弹卡、卡类型；值在 debug 下才记 |
| 提交 | `commit{decision, name, result}` | approve/edit/reject 与结果 |
| 守卫 | `guard{claimed_without_commit, prelude_leaked}` | 完成态守卫是否触发；写前文案是否已流出 |

写入位置（四个，不新增表）：

1. `result.meta.decision` → 随现有 `result` SSE 事件返回，测试可直接断言；
2. `logger.info("assistant_turn %s", json)` → 结构化日志，形态对齐 `write_flow._audit_write` 的 `write_commit user= session= tool= args=`；
3. Langfuse metadata（`trace_config("assistant", ...)` 追加 `decision` 键）；
4. 长期检索需求出现时再从日志抽取入库，默认不落库，避免新增表与隐私面。

### 11.2 step 事件（补回节点粒度）

单节点内部每个阶段调用 `observability/events.step(stage, **meta)`，底层走 LangGraph custom stream writer。事件类型 `("step", {...})`，`stage ∈ understand / prefetch / tool / card / commit`。仅 `Settings.debug_assistant=true` 或请求带 debug 时推送；SSE 对外协议（delta/interrupt/result/done）不变；未启用时为 no-op。

### 11.3 span 补齐（复用 `app/llm/trace.py`）

`observe_span:62-92` 与 `trace_config:40-50` 现成可用。新增四个 span 与必带 metadata：`assistant.understand`(intent/source/confidence/degraded)、`assistant.prefetch.<intent>`(tools/ok)、`assistant.tool.<name>`(guarded/keys/ok)、`assistant.card`(name/rows)。未配 Langfuse key 时空跑。

### 11.4 对拍与回放

- **黄金集对拍**：`evaluation/run.py` + `evaluation/datasets/assistant_intent.jsonl`（阶段 1.5 扩为百条级、每类 ≥10，带 `is_write_turn` 与可接受混淆白名单）；阶段 2/3 前后各跑一次，逐行输出 `intent / source / 是否弹卡 / 卡类型 / 工具序列` 的 diff 表；门禁按"每类召回 + 安全类 1.0 + 写轮 100%"判定。
- **可接受混淆白名单**：如 `kitchen → guide` 可接受、`refuse → meals` 不可接受、`refuse → *` 任一即硬失败；白名单按"源类 → 目标类"的方向声明在数据集配置里。
- **确定性回放**：`tests/fake_chat.py` 固定模型输出 + checkpointer `aget_state` 从任意 thread 导出 state 片段（含 `decision`），复现"为什么没弹卡"。
- **断言固化**：阶段 2 加"`resolve_turn` 调用次数 == 1 且 `decision.source` 非空"；阶段 3 加"单节点 run 的 step 事件条数 ≥ 原图可见步骤数"、"`decision` 缺席时 `buffer_write_turn` 不得被调用"。

### 11.5 开关与成本

- `Settings.debug_assistant`（默认 false）：控制 step 事件推送与账本详略（false 只记 `keys`，不记 card args、用户原话等值）。
- `observability/*` 全部 try/except 包裹，失败仅 warning（对齐 `trace.observe_span` 既有约定）；守卫不读取账本。
- 阶段 3 输出对比表：单轮总延迟、意图判定调用位（改前 3 处 / 改后 2 处；模型调用 1 次）、LLM/qwen 调用次数、预取工具次数、step 事件条数、**首 token 延迟**（验证缓冲未拖慢查询轮）。

---

## 12. 风险与缓解

| 风险 | 影响面 | 缓解 |
| --- | --- | --- |
| 确认卡协议 / checkpoint 兼容 | HITL 全链路 | 阶段 1 只搬移；阶段 3 前后各跑一遍 HITL 回归 |
| ContextVar 工具绑定并发串号 | `agent_tools` 执行正确性 | 入口 `bind_call` 硬性前置 + 并发串号测试 |
| meal_plan 草稿与 `_normalize_decisions` 强制 edit | 方案保存流程 | 阶段 3 前后对拍覆盖 |
| 冰箱批量删除补偿路径 | 数据一致性 | 保留原逻辑，纳入契约测试 |
| 医疗边界漏拦 | 合规红线 | `boundary` 置于最前、不依赖模型；安全类黄金集召回 1.0 |
| 写前文案泄露 | 用户体验 / 误导 | 缓冲判定在 agent 首字前、按 `langgraph_node` 触发；`prelude_leaked` 计量漏口；取消后守卫替换答案 |
| 守卫误放行 | 假成功 | 证据改为结构化 `committed`；`invoke_guarded_write` 透传 JSON；守卫不读账本 |
| 观测侵入主链路 | 回答可用性 | 全量 try/except + 默认 no-op；账本只记字段键与耗时，debug 才记参数值 |
| 对拍口径漂移 | 验收扯皮 | 安全类零差异 + 业务差异逐条附 `source` + 按类召回门禁，不设全量 exact |
| 规则删除后边界用例回归 | 业务行为 | 阶段 1.5 先出契约表；`rule_route` 断言中"意图"栏迁黄金集 |

---

## 13. 附录：证据索引

| 事实 | 位置 |
| --- | --- |
| `resolve_intent` 五层与 forced 短路 | `agents/intent.py:183-219`、`:190-191` |
| 规则优先级链 | `agents/intent.py:96-135` |
| 硬边界二次挑拣 | `agents/intent.py:163-180` |
| 医疗拉回 if ×3 | `agents/intent.py:202-204`、`:209-210`、`:217-218` |
| `resolve_intent` 三处调用位 | `agents/runtime.py:341`、`agents/orchestrator.py:125`、`agents/runtime.py:226` |
| 写/查判定 | `agents/write_detect.py:111-152` |
| 确认句两份 | `agents/intent.py:91`、`agents/write_detect.py:155-158` |
| `_WRITE_FLOWS` 两份 | `agents/intent.py:93`、`agents/write_detect.py:54` |
| `LOAD_INTENTS` 死代码 | `agents/query_flow.py:17-26` |
| kitchen 预取关键词分流 | `agents/query_flow.py:39-55` |
| 图缓存 + live tool | `agents/orchestrator.py:46`、`:92-114`、`:198-201`、`:249-250` |
| 固定文案 | `agents/orchestrator.py:32-42`、`:146-153`、`:178-195` |
| 流式隐藏 / 完成态守卫 / 数字核对 | `agents/runtime.py:215-228`、`:231-239`、`:266-292` |
| 批量删除 + 补偿 | `agents/write_flow.py:593-673` |
| 参数白名单两套 | `agents/write_flow.py:86-128`、`:676-702` |
| guarded 工具返回文案 | `agents/write_flow.py:805-819` |
| `guard_write` 与 `InjectedState` | `tools/common.py:68-90`、`:74` |
| API `intent` 字段 | `modules/assistant/schemas.py:14`、`modules/assistant/router.py:45`、`modules/assistant/router.py:74` |
| 前端 `askAssistant` 无调用点 | `frontend-vue/src/api.js:361`（定义），全仓无调用 |
| 黄金集规模 | `evaluation/datasets/assistant_intent.jsonl`（909 字节 / 14 行） |
| 硬编码阈值 | `evaluation/run.py:83` |
| eval 调用非同构 | `evaluation/run.py:32`（直接 `resolve_intent`） |
| 导入边界闸门 | `tests/test_import_boundaries.py` |
