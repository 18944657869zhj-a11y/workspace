# 膳识家后端调用索引

硬规则：`router → service → (可选) ai/*`；**`ai/*` 不 import `modules.*`**（上下文由 Service 组装后以纯数据传入）；领域规则在 `domain/`；助手才用技能注册表。

| 能力 | HTTP | Service | AI / 编排 | 存储 |
|------|------|---------|-----------|------|
| 识图 | `POST /api/recognize/food` | `modules/recognize` | `ai/recognize` | ingredient 表 |
| 手填分析 | `POST /api/recognize/manual` | `modules/recognize` | 本地换算（无 LLM） | ingredient 表 |
| 冰箱库存 | `GET/POST/PUT /api/fridge/ingredients*` | `modules/fridge` | — | fridge_items |
| 冰箱拍照草稿 | `POST /api/fridge/recognize` | `modules/fridge` | `ai/fridge` | 不落库至确认 |
| 清库存菜谱 | `POST /api/fridge/clear-stock-recipes` | `modules/fridge` → kitchen 菜谱入口 | `ai/recipe` | fridge + LLM |
| 吃什么/烹饪 SSE | `POST /api/what-to-eat/recipes/stream` | `modules/kitchen` | `ai/recipe` | checkpointer |
| 菜谱同步 | `POST /api/what-to-eat/recipes` | `modules/kitchen` | **同一** `ai/recipe` | — |
| 食查查 | `POST /api/label/check` | `modules/kitchen` | `ai/label` | additives + profile |
| 知识问答 | `POST /api/knowledge/ask` | `modules/knowledge` | llm + `rag/` | Milvus / Redis |
| 健康助手 | `POST /api/assistant/chat` | `modules/assistant` | `ai/assistant` 意图路由 + skills | 调上述 Service |
| 营养汇总 | `GET /api/nutrition/*` | `modules/nutrition` | — | meals |

## 共享上下文

`ai/recipe/context.py`（原 `graphs/context`）读冰箱/餐食/营养时 **必须传 `user_id`**。

## Bert（延期）

仅考虑用于助手意图分类。升级条件：≥500 条标注意图，且规则+LLM 路由成本或准确率成为瓶颈。首期未引入。

## 观测

LLM 调用经 `app/llm/trace.py` 的 `trace_config`；配置 Langfuse key 后按 `feature` 查看。

## LLM JSON

文本侧优先 `with_structured_output`（`invoke_json(..., schema=...)` / `invoke_structured`）；`parse_json` 仅作兜底。视觉 JSON 暂不绑 schema。
