---
description: 写新代码前先找现成实现，禁止重复造轮子
alwaysApply: true
---

# 复用优先：先找再写

写任何工具函数、常量、格式化、校验、组件之前，按顺序找一遍，命中即停：

1. **本项目已有实现**——先 Grep 再动手。现成的例子：`api.js` 的 `safeJson`/`post`/`localDate`、`app/common/` 的 `success`/`failure`/`stage_event`、`app/infra/` 的 `session_scope`、`app/modules/ingredient/` 的 `get_default_repo`、`app/domain/nutrition.py` 的换算函数、`app/rag/` 的检索与切分组件。
2. **Python 标准库 / JS 原生 API**——`pathlib`、`datetime`、`json`、`Intl`、`structuredClone`、`crypto.randomUUID`、`Array.from`。
3. **已安装依赖**——fastapi、sqlalchemy、pydantic、langchain-text-splitters、langchain-milvus、pymilvus、openai、vue。装了没用上就先看它有没有现成能力。
4. 以上都不行，才写最小实现。

同一段逻辑出现第二次就抽出来复用，不允许复制粘贴后改一改。

判断「手写是否合理」的标准：手写版是否更可预测、更短、且没有已存在的同名实现。三个都不满足才算重复造轮子。
