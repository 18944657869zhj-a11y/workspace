"""长期记忆工具：让模型在对话中按 Hermes 风格维护有界记忆条目。

提供 add/replace/remove 三个动作（无 read，记忆已注入 system prompt）；免确认卡直接落库，
写入前后走与后台反思相同的安全/档案冲突/容量/重复校验；失败返回可读 JSON，不阻断主回答。
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool
from sqlalchemy.orm import Session

from app.agents.kernel.context import current_state
from app.agents.observability.events import step
from app.modules.assistant.memory_ops import apply_memory_operation
from app.modules.assistant.repository import AssistantRepository
from app.modules.profile.service import ProfileService
from app.tools.common import json_tool


def memory_tools(session: Session, user_id: int) -> list[BaseTool]:
    """组装记忆管理工具；按当前请求用户/会话隔离。"""

    @tool
    def manage_memory(
        action: str,
        target: str = "",
        kind: str = "",
        content: str = "",
        old_text: str = "",
    ) -> str:
        """管理长期记忆（Hermes 式有界条目）：action=add/replace/remove。

        target=user 放用户偏好/忌口/口味（常配 kind=taste/avoid）；target=memory 放 Agent 笔记/习惯（常配 kind=habit/other）；
        kind 只能是 taste/avoid/habit/other；replace/remove 用 old_text 填旧条目里的唯一片段。
        记忆接近容量上限时 add 会返回 current_entries 与 usage，请先用 replace 合并或 remove 淘汰再 add。
        只记录稳定偏好/忌口/习惯/目标/纠正；一次性问答、冰箱库存、今日饮食、医疗用药不要记。
        记忆已注入上下文，无需读取；重复条目会被拒绝。
        """
        state = current_state()
        uid = int(state.get("user_id") or user_id)
        sid = str(state.get("session_id") or "")
        repo = AssistantRepository(session)
        profile = ProfileService(session).get_profile(uid)
        op = {
            "action": action,
            "target": target,
            "kind": kind,
            "content": content,
            "old_text": old_text,
        }
        result = apply_memory_operation(
            repo, user_id=uid, profile=profile, op=op, source_session_id=sid
        )
        try:
            step("memory", action=action, ok=bool(result.get("ok")))
        except Exception:  # noqa: BLE001
            pass
        result["message"] = result.get("message") or ("已更新长期记忆" if result.get("ok") else "记忆操作未生效")
        return json_tool(result)

    manage_memory.metadata = {"memory_tool": True}
    return [manage_memory]
