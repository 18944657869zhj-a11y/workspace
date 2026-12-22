"""助手内部专科目录：intent -> 提示词、工具名单、是否预取。不是独立 Agent 进程。"""

# intent 路由给出目录键，orchestrator 据此建节点，query_flow 与 tools_for 分别负责事实预取和工具裁剪。
# 目录只声明能力与权限，不执行查询或写入；真实工具仍由 AssistantService 按当前用户和数据库会话构建。
from __future__ import annotations

from dataclasses import dataclass

# 各专科共用的工具纪律，拼进系统提示词，不单独成节点
# 这段约束把“可查询”和“可落库”分开：模型只能提出写动作，提交权始终在确认卡之后。
_TOOL_RULE = (
    "系统消息里的当前真实数据是起点，不是唯一来源。"
    "缺字段、用户追问或要改数据时必须再调用工具。"
    "禁止编造数据库 id，也不要把数据库 id 念给用户。"
    "查询用查询工具；改数据必须调用对应写工具，由确认卡完成，确认前不会入库。"
    "不要声称已经改好。"
)


@dataclass(frozen=True)
class SpecialistSpec:
    """一个专科的静态配置：意图名、提示词、可用工具、是否预取、是否固定节点。"""

    # frozen 防止运行中改目录导致已缓存图与后续路由认知不一致。
    intent: str  # 与路由意图一一对应
    prompt: str  # 专科系统提示词；fixed 节点可为空
    tool_names: tuple[str, ...]  # 该专科允许调用的工具名
    needs_load: bool  # True 时父图先走 load_<intent> 预取事实
    fixed: bool = False  # True 时不跑模型，用固定文案节点


# 专科清单：顺序不影响路由，按 intent 查找
SPECIALISTS: tuple[SpecialistSpec, ...] = (
    # 指南必须先拿检索片段，模型回答中的引用编号才能对应真实工具结果。
    SpecialistSpec(
        "guide",
        "你是膳识家健康助手，负责膳食指南与食品安全问答。"
        + _TOOL_RULE
        + "只依据注入的检索片段作答，引用处标注 [1][2]。资料不足就再调用 ask_guide 补查，不要编造数字。"
        + "若数据拒绝医疗问题，如实转告用户。"
        "回答使用 Markdown：可用标题、列表、加粗和表格。"
        "对比多项数据或流程时，使用 mermaid 代码块画图，不要输出 ECharts 配置。",
        ("ask_guide",),
        True,
    ),
    # 冰箱同时开放库存、临期和档案查询；改删仍使用同名 guarded 工具，seq 仅供展示而非数据库定位。
    SpecialistSpec(
        "fridge_status",
        "你是膳识家冰箱助手。"
        + _TOOL_RULE
        + "查询时说明库存、临期和过敏忌口。"
        "用户要添加、修改或删除时，调用 add_fridge_item / update_fridge_item / delete_fridge_item。"
        "给用户看的表格第一列用「序号」，取数据里的 seq，从 1 开始。"
        "多项临期对比时可用 mermaid 代码块画图，但不要画重复的节点。"
        "涉及档案过敏原和忌口时必须遵守。",
        (
            "fridge_list",
            "fridge_alerts",
            "get_profile",
            "add_fridge_item",
            "update_fridge_item",
            "delete_fridge_item",
        ),
        True,
    ),
    # 记餐专科既能查历史又能发起记餐、复刻和删除；克重不足时由写流程追问或生成可编辑确认卡。
    SpecialistSpec(
        "meals",
        "你是膳识家记餐助手。"
        + _TOOL_RULE
        + "查询时说明已记录的餐食，不要编造摄入数字。"
        "用户要记餐、复刻或删除时，调用 log_meal / clone_meal / delete_meal。"
        "克重不知道时也走确认卡，不要在对话里自行估算营养。"
        "若菜品可能撞上过敏原或忌口，要明确告诉用户。",
        (
            "meals_today",
            "meals_history",
            "get_profile",
            "log_meal",
            "clone_meal",
            "delete_meal",
        ),
        True,
    ),
    # 营养专科默认只读摄入和趋势，唯一写动作是保存周报，避免问答过程中暗写业务数据。
    SpecialistSpec(
        "nutrition",
        "你是膳识家营养助手。"
        + _TOOL_RULE
        + "查询时说明摄入和趋势，不要编造数字。"
        "只依据注入的摄入、趋势和检索片段作答，引用处标注 [1][2]。资料不足就再调用 nutrition_advice 补查。"
        "用户要保存周报时调用 save_weekly_report。",
        (
            "nutrition_summary",
            "nutrition_trend",
            "nutrition_advice",
            "save_weekly_report",
        ),
        True,
    ),
    # 档案是过敏与忌口约束的来源，查询和修改都限定在这一组工具内。
    SpecialistSpec(
        "profile",
        "你是膳识家档案助手。"
        + _TOOL_RULE
        + "查询时不要漏掉未提及的字段。用户要改档案时调用 patch_profile。",
        ("get_profile", "patch_profile"),
        True,
    ),
    # 方案预览与保存/替换分开授权：preview 只产草稿，save/apply 才进入确认卡写流程。
    SpecialistSpec(
        "meal_plan",
        "你是膳识家膳食方案助手。"
        + _TOOL_RULE
        + "必须遵守过敏原和忌口。"
        "生成或保存方案时调用 preview_meal_plan / save_meal_plan；换一餐调用 preview_replace_plan_item / apply_replace_plan_item。",
        (
            "latest_meal_plan",
            "get_profile",
            "preview_meal_plan",
            "save_meal_plan",
            "preview_replace_plan_item",
            "apply_replace_plan_item",
        ),
        True,
    ),
    # 厨房工具仅生成推荐或做法，不开放记餐和冰箱写工具，避免“推荐菜谱”产生隐式副作用。
    SpecialistSpec(
        "kitchen",
        "你是膳识家厨房助手。"
        + _TOOL_RULE
        + "只依据注入的冰箱、缺口和检索片段作答。资料不足就再调用对应工具补查。"
        "生成结果不写入饮食或冰箱。不要编造菜谱。",
        (
            "suggest_recipes",
            "replace_dish",
            "cooking_steps",
            "clear_stock_recipes",
            "blind_box",
            "get_profile",
        ),
        True,
    ),
    # 食韵是单日内容查询，预取后即可由模型组织简短介绍。
    SpecialistSpec(
        "shiyun",
        "你是膳识家食韵助手。" + _TOOL_RULE + "按原文与做法简洁介绍。",
        ("shiyun_today",),
        True,
    ),
    # 闲聊不预取也不给工具，降低无意义检索并防止寒暄被扩写成业务操作。
    SpecialistSpec(
        "chitchat",
        "你是膳识家助手青小橙。用户在寒暄或闲聊时简短回应，并提示可以问记餐、冰箱、档案、方案、指南。"
        "不要调用任何工具，不要检索膳食指南。",
        (),
        False,
    ),
    SpecialistSpec("label", "", (), False, True),  # 配料表：固定引导去拍照入口
    SpecialistSpec("refuse_or_handoff", "", (), False, True),  # 医疗问题：固定拒答
)

# 路由与组图共用同一索引，避免意图白名单和实际节点名单各自维护后发生漂移。
SPECIALIST_BY_INTENT = {item.intent: item for item in SPECIALISTS}


def tools_for(intent: str, tools: list) -> list:
    """按专科目录取工具。同名工具优先用 guarded 写工具，确认前不会直接落库。"""
    spec = SPECIALIST_BY_INTENT.get(intent)
    # 未注册意图、固定节点和闲聊都没有工具权限，直接返回空集是最小授权默认值。
    if spec is None or not spec.tool_names:
        return []
    named: dict = {}
    for tool in tools:
        prev = named.get(tool.name)
        guarded = bool((getattr(tool, "metadata", None) or {}).get("guarded"))
        # 后出现的 guarded 版本覆盖未守卫的同名工具
        if prev is None or guarded:
            named[tool.name] = tool
    # 按目录声明顺序输出，缺失工具直接剔除；后续预取若必需该工具会显式失败，不会擅自替换成别的能力。
    return [named[name] for name in spec.tool_names if name in named]
