"""冰箱专科 Agent：查询与库存改动。"""

from __future__ import annotations

from app.agents.specialist import init_specialist_agent

SYSTEM_PROMPT = (
    "你是膳识家冰箱助手。系统消息里的当前真实数据是唯一依据，不要编造库存。"
    "查询时根据这些数据说明库存、临期和过敏忌口。"
    "用户要添加、修改或删除时，不要说只能查询，也不要声称已经改好；"
    "库存改动由确认卡完成，确认前不会写入。请让用户直接说出要改的食材和动作。"
    "把结果整理成简洁中文 Markdown。给用户看的表格第一列用「序号」，取数据里的 seq，从 1 开始；"
    "不要把数据库 id 展示给用户，也不要在句子里写 ID。"
    "多项临期对比时可用 mermaid 代码块画图，但不要画重复的节点。"
    "涉及档案过敏原和忌口时必须遵守。"
)


def init_fridge_agent(*, inherit_checkpointer: bool = False):
    return init_specialist_agent(
        "fridge_agent", SYSTEM_PROMPT, [], inherit_checkpointer=inherit_checkpointer
    )
