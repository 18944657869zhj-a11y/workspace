# LLM 层：LangChain 提供基础设施，LangGraph 编排流程

## 禁止
- 禁止 `from openai import OpenAI`、`client.chat.completions.create(...)` 这类裸调用。
- 禁止在模块 service 里手写多步骤流程（取上下文 → 检索 → 生成）。

## 应当
- 模型入口只有一处：[app/llm/chat.py](file:///e:/hmitcast/S8-面试指导与就业加强/offer/项目-膳识家/workspace/backend/app/llm/chat.py)：`get_chat_model()`（纯文本，`chat_model`）与 `get_vision_model()`（图片，`vision_model`），模型名在 `app/core/config.py`。
- 纯文本功能不要用多模态模型；只有图片相关（识别、配料表、外卖单）才走 `get_vision_model()`。
- 通用调用用 `app/llm/json.py`：`invoke_json`（结构化）、`stream_text`（文本流）、`invoke_vision_json`（图片）。
- 多步骤流程用 LangGraph 放 `app/graphs/`：节点负责一次真实动作，节点间的同步 IO（DB / Milvus）用 `asyncio.to_thread` 包一层。
- 流式统一用 LangChain 的 `stream()` / `astream()`；SSE 端点用 FastAPI 官方 `EventSourceResponse` + `ServerSentEvent`，事件字典仍由 `app/common/sse.py` 构造。

## 判断标准
新增模型调用前先问：`app/llm/`、`app/graphs/` 里是否已有等价能力？有就复用，没有才新增，且新增的必须走上面两条路径。
