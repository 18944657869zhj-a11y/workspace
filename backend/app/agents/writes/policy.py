"""写入分流：本轮是查询还是写入，以及对应的 write action。"""

# 上游是已确定专科意图的用户原话，下游 write_extract/prepare_write 依据动作名组织确认卡。
# 本模块只判断“是否想改数据”，不定位数据库对象、不执行工具；模型候选动作也必须通过本地白名单。
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from app.agents.writes.contract import ADD_VERBS, WRITE_FLOWS, WRITE_TOOLS
from app.domain.fridge import INGREDIENT_CATEGORIES
from app.infra.cache import cache_get, cache_set
from app.llm.json import ainvoke_structured

# 冰箱删除动词；「没删」也算跟进，避免用户追问时被当成新查询
# 删除词覆盖口语和否定跟进，后续仍需对账真实库存，命中正则本身不代表可以删除。
_FRIDGE_DELETE = re.compile(r"(删除|删掉|删了|丢掉|去掉|移除|不要了|没删|没有删)")
# 修改词用于进入 update 流程，具体修改字段由 write_extract 再解析。
_FRIDGE_UPDATE = re.compile(r"(改成|改为|改一下|更新|修改|没改)")
# 添加动词片段由 writes/contract.py 统一维护，供意图正则和食材名抽取共用。
_FRIDGE_ADD = re.compile(rf"({ADD_VERBS}|没加|没有加)")
# 餐食删除只识别明确删除词，目标餐次由历史记录唯一匹配后才可确认。
_MEAL_DELETE = re.compile(r"(删除|删掉|删了|去掉)")
# 记餐：明确说记，或餐次+克重，或「午饭吃了」
_MEAL_LOG = re.compile(
    r"(记一餐|记午餐|记早餐|记晚餐|记下午餐|帮我记录|记录一下|记录这顿|记录早餐|记录午餐|记录晚餐|"
    r"(午餐|早餐|晚餐|加餐).{0,8}(克|g)|"
    r"(早餐|午餐|晚餐|早饭|午饭|晚饭|加餐).{0,6}吃了)"
)
# 用户在追问「记上了没有」，仍按记餐写流程处理
_MEAL_NOT_LOG = re.compile(r"(没看到|没有记|没记上|没记录|没有记录|记录了呀|记录了吗|记录成功了吗)")
# 档案中的过敏、忌口和口味词可直接触发修改候选，但最终仍要有实际字段并经过确认卡。
_PROFILE_WRITE = re.compile(
    r"(改成|改为|修改|更新|改档案|加上|去掉|添加|删除|过敏|忌口|口味|胖了|瘦了|长胖|变胖|变瘦|重了|轻了|增重|减重|涨了)"
)
# 方案生成/预览和保存/替换共用入口，具体动作在下面按动词组合细分。
_PLAN_WRITE = re.compile(r"(生成|保存|换一餐|换掉)")
# 周报必须同时出现“保存”和周报语义，单纯查看趋势不会被当成写入。
_NUTRITION_WRITE = re.compile(r"保存.{0,8}(周报|营养周报)|(周报|营养周报).{0,6}保存")
# 查询口吻：有什么/多少/吗。写动词同时出现时不算纯查询
# 该正则用于抑制草稿纠偏和误弹卡，不替代各专科的正常查询能力。
_QUERY_TURN = re.compile(r"(有什么|有哪些|有没有|怎么样|多少|临期|快坏了|吗\s*[？?]?$)")
# 纯食材名：短词、无问句语气、无领域查询词。冰箱专科下单独说一个名字视为添加候选，
# 弹确认卡让用户核对即可；直接回答「已记录」则是无依据的假成功。
_BARE_INGREDIENT = re.compile(r"^[\u4e00-\u9fa5A-Za-z0-9]{1,8}$")
# 含动作/指代/介词的整句不是裸食材名，避免「买了盒牛奶放进冰箱」被整句当成名字。
_BARE_EXCLUDE = re.compile(
    r"(什么|怎么|多少|有没有|哪些|如何|为什么|吗|呢|吧|啊|呀|确认|确定|好的|是的|可以|谢谢|你好|再见"
    r"|买|放|把|给|帮|有|在|了|和|跟|请|要|这|那|我|你)"
)
# 模型可提交的落库动作严格等于共享写工具白名单，preview 等只读动作不在其中。
_WRITE_ACTIONS = frozenset(WRITE_TOOLS)


class WriteExtract(BaseModel):
    """写入抽取结果：规则和 LLM 共用这一份字段。"""

    # 空字符串、None 和空列表统一表示“用户未提供”，后续合并时不能用模型猜值覆盖规则已提取的值。
    action: str = ""  # 写动作名，空表示本轮不是写入
    name: str = ""  # 冰箱食材名或档案相关名称
    quantity: str = ""
    location: str = ""
    category: str = ""
    expiry_date: str = ""
    meal_type: str = ""
    meal_date: str = ""
    foods: list[dict[str, Any]] = Field(default_factory=list)  # 记餐菜名/克重
    dish_name: str = ""
    nickname: str = ""
    gender: str = ""
    age: int | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    activity_level: str = ""
    goal: str = ""
    allergens_add: list[str] = Field(default_factory=list)
    allergens_remove: list[str] = Field(default_factory=list)
    avoid_foods_add: list[str] = Field(default_factory=list)
    avoid_foods_remove: list[str] = Field(default_factory=list)
    preferences_add: list[str] = Field(default_factory=list)
    preferences_remove: list[str] = Field(default_factory=list)
    plan_type: str = ""  # day / week
    # state 和 count 只用于缩小冰箱删除候选集，不能直接替代最终 item_id 对账。
    state: str = ""  # 冰箱删除：expired / expiring
    count: int | None = None  # 用户说的删除件数
    ask: str = ""  # 信息不够时的追问


class WriteDecision(WriteExtract):
    """关键词没命中时，模型判断本轮要不要改数据。"""

    # write 与 action 必须同时成立；仅 write=true 而没有合法动作会被分类入口降级为查询。
    write: bool = False


def is_bare_ingredient(text: str) -> bool:
    """纯食材名短句：无查询语气、无写动词，单独说名字时按添加候选处理。"""
    blob = (text or "").strip()
    if not blob or not _BARE_INGREDIENT.fullmatch(blob):
        return False
    if _BARE_EXCLUDE.search(blob) or _QUERY_TURN.search(blob):
        return False
    # 已经带明确写动词的交给 write_action 正常分流，不算裸名字
    return not (_FRIDGE_ADD.search(blob) or _FRIDGE_DELETE.search(blob) or _FRIDGE_UPDATE.search(blob))


def write_action(intent: str, text: str) -> str:
    """查询返回空；写操作返回动作名。分流和抽取共用这一份判定。"""
    blob = text or ""
    if intent == "fridge_status":
        # 删除优先于修改、添加，避免「删掉再加」被判成添加
        # 一个回合只产一个主动作，复合操作需在后续对话中分开确认。
        if _FRIDGE_DELETE.search(blob):
            return "delete_fridge_item"
        if _FRIDGE_UPDATE.search(blob):
            return "update_fridge_item"
        if _FRIDGE_ADD.search(blob):
            return "add_fridge_item"
        # 纯食材名（如「青草蛋糕」）：走添加确认卡而不是让专科自由回答「已记录」。
        if is_bare_ingredient(blob):
            return "add_fridge_item"
        return ""
    if intent == "meals":
        # 删除优先于复刻和记餐，防止含“吃了”的删除句重新生成记餐卡。
        if _MEAL_DELETE.search(blob):
            return "delete_meal"
        if "复刻" in blob:
            return "clone_meal"
        if _MEAL_LOG.search(blob) or _MEAL_NOT_LOG.search(blob):
            return "log_meal"
        return ""
    if intent == "profile":
        # 返回候选不代表已修改，空字段会在 prepare_write 中触发追问。
        return "patch_profile" if _PROFILE_WRITE.search(blob) else ""
    if intent == "meal_plan":
        if not _PLAN_WRITE.search(blob):
            return ""
        # 替换必须先定位已保存方案项并生成预览草稿，不能直接把用户一句话写进方案。
        if re.search(r"(换一餐|换掉)", blob):
            return "apply_replace_plan_item"
        # 单独“保存”复用最近方案草稿；含“生成”时先预览，再由 prepare_write 转成保存确认卡。
        if "保存" in blob and "生成" not in blob:
            return "save_meal_plan"
        # preview_meal_plan 本身不落库，后续确认卡的真实动作是 save_meal_plan。
        return "preview_meal_plan"
    if intent == "nutrition":
        return "save_weekly_report" if _NUTRITION_WRITE.search(blob) else ""
    return ""


def is_write_turn(intent: str, text: str) -> bool:
    """本轮是否命中写动作。流式隐藏中间文本时用。"""
    # 这里只使用确定性规则来控制中间文本可见性，最终是否弹卡仍由完整写流程判断。
    return bool(write_action(intent, text))


def is_query_turn(text: str) -> bool:
    """本轮是在问情况，不能因为上一句要改数据就弹出确认卡。"""
    blob = (text or "").strip()
    # 「不知道多少克」是记餐追问，不是查询
    # 特判让写流程继续按常见份量补克重，而不是因“多少”退出记餐草稿。
    if re.search(r"(不知道|不清楚|不记得).{0,8}(多少|克|重量|多重)", blob):
        return False
    # 同时带明确写动词的问句仍进入写链，例如“把这份加上可以吗”。
    return bool(blob) and bool(_QUERY_TURN.search(blob)) and not re.search(
        r"(加一份|加一个|加个|加份|加点|添加|加上|放进|加进|删除|删掉|删了|改成|改为|保存)",
        blob,
    )


def fridge_delete_followup(text: str) -> bool:
    """删除还没确认时，这些跟进句继续同一张删除，不当成新查询。"""
    blob = (text or "").strip()
    # 空句无法提供删除意图，不允许仅凭旧草稿继续。
    if not blob:
        return False
    # 明确询问库存且不含删除词时让位给正常查询，避免草稿长期绑架路由。
    if re.search(r"(有什么|有哪些|有没有|怎么样|多少|临期)", blob) and not _FRIDGE_DELETE.search(blob):
        return False
    # 极短删除指令可以沿用先前候选对象，后续 prepare_write 会决定是否复用 draft_ids。
    if re.sub(r"[\s，。！？、,.!?]", "", blob) in {"删除", "删掉", "删了"}:
        return True
    # 纠正和催促语表示仍在讨论上一轮操作，而不是发起独立业务查询。
    return bool(re.search(r"(认真|刚才|都说了|你说了)", blob))


def decide_cache_key(user_id: int, text: str) -> str:
    """写判定缓存键：按用户 + 原话末 240 字，避免同一句反复打模型。"""
    # 末尾通常包含当前指令，截尾既限制键长也保留近期多轮文本的最后语义；不同用户不共享判定。
    return f"asst_write_decide:{int(user_id)}:{(text or '')[-240:]}"


def _classify_prompt() -> str:
    """写/查分类提示词：只看本轮这一句，不参考更早对话。"""
    # 函数封装让分类入口复用同一段契约，本函数不执行任何模型返回的 action。
    return (
            "只判断本轮这一句是否要求修改膳识家数据，不要参考更早的对话。"
            "只查询、询问有没有、看趋势或周报时 write=false，action 留空。"
        "用户要添加、删除、修改、记餐、复刻、生成或保存时 write=true。"
        "action 只能是 add_fridge_item/update_fridge_item/delete_fridge_item/"
        "log_meal/clone_meal/delete_meal/patch_profile/preview_meal_plan/"
        "save_meal_plan/apply_replace_plan_item/save_weekly_report。"
        "quantity 只填正整数。"
        f"category 只能是{'/'.join(INGREDIENT_CATEGORIES)}，按食材名推测。"
        "从上下文提取字段，没说的留空。不要执行写入。"
    )


async def classify_write(intent: str, text: str, user_id: int = 0, cache_text: str = "") -> dict[str, Any]:
    """关键词没命中时，用上下文判断要不要改数据。"""
    # 非写专科直接返回否定，不访问 Redis 或模型，保持查询链低延迟。
    if intent not in WRITE_FLOWS:
        return {"write": False, "action": ""}
    # cache_text 可用当前短句作键，而 text 可带必要的近期上下文参与抽取。
    key = decide_cache_key(user_id, cache_text or text)
    cached = cache_get(key)
    # 只有含 write 字段的字典才是完整判定，损坏或旧格式缓存不能进入写流程。
    if isinstance(cached, dict) and "write" in cached:
        return cached
    try:
        # 模型只负责补齐规则无法识别的候选，不会在本函数内调用业务工具。
        parsed = await ainvoke_structured(
            WriteDecision,
            _classify_prompt(),
            f"意图：{intent}\n用户：{text}",
            feature="assistant_write",
            run_name="write.classify",
        )
        data = parsed.model_dump()
    except Exception:  # noqa: BLE001
        # 失败按非写入处理，避免模型服务异常时误弹卡或误写。
        data = {}
    action = str((data or {}).get("action") or "")
    # 模型说要写，但 action 不在白名单里，仍当查询
    # 布尔值和动作名双重校验，防止模型返回任意函数名进入后续工具索引。
    write = bool((data or {}).get("write")) and action in _WRITE_ACTIONS
    # 非写结果强制清空 action，防止下游误把未授权候选当成有效动作。
    decided = {**(data or {}), "write": write, "action": action if write else ""}
    # 十分钟缓存同时保存肯定与否定结果，减少重复分类；失败否定也只是短期降级。
    cache_set(key, decided, ttl_sec=600)
    return decided


def cached_write_decision(user_id: int, text: str) -> dict[str, Any]:
    """读取已缓存的写判定；没有则返回空字典，由调用方再走规则或模型。"""
    # 只读缓存不触发新模型调用，prepare_write 可把它与规则结果合并且保持规则优先。
    data = cache_get(decide_cache_key(user_id, text))
    return data if isinstance(data, dict) else {}


# 短确认句（确认/好的/可以…）：去掉空白和标点后整句匹配；口径取原两处超集。
_ACK = re.compile(r"^(确定|确认|好的|是的|可以|行|嗯|ok|OK|嗯嗯)$")


def is_ack_confirmation(text: str) -> bool:
    """用户短确认句（确认/好的/可以…）：没有待确认卡时要明确回绝，不让模型编失败原因。"""
    ack = re.sub(r"[\s，。！？、,.!?~～]", "", (text or "").strip())
    return bool(_ACK.fullmatch(ack))
