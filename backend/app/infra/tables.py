"""业务表模型：餐食记录、餐食明细、冰箱食材。

字段与原来 main.py 里的内存 dict 一一对应。
所有表统一带审计字段与逻辑删除标记（见 AuditMixin），查询时必须过滤 is_deleted。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infra.db import Base


class AuditMixin:
    """审计 + 逻辑删除字段，所有业务表共用。

    逻辑删除：is_deleted=1 表示已删除，物理行保留以便追溯；
    deleted_at 记录删除时间，便于审计与恢复。
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), comment="创建时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), comment="最后更新时间"
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, comment="创建人用户ID，NULL 表示系统写入"
    )
    updated_by: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, comment="最后更新人用户ID，NULL 表示系统写入"
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", index=True, comment="逻辑删除标记：0未删除 1已删除"
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, comment="逻辑删除时间，未删除为 NULL"
    )


class User(AuditMixin, Base):
    """用户账号表。"""

    __tablename__ = "users"
    __table_args__ = {"comment": "用户账号表"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True, comment="登录用户名/手机号")
    password_hash: Mapped[str] = mapped_column(String(200), comment="PBKDF2 密码哈希")
    nickname: Mapped[str] = mapped_column(String(50), default="膳识家用户", comment="昵称")
    avatar: Mapped[str] = mapped_column(String(20), default="🥬", comment="头像表情或URL")

    profile: Mapped[UserProfile | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan", lazy="selectin"
    )


class UserProfile(AuditMixin, Base):
    """用户健康档案：决定每日营养目标与食查查/膳食方案硬约束。"""

    __tablename__ = "user_profiles"
    __table_args__ = {"comment": "用户健康档案表"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True, comment="所属用户ID"
    )
    gender: Mapped[str] = mapped_column(String(10), default="female", comment="性别：male/female")
    age: Mapped[int] = mapped_column(Integer, default=28, comment="年龄")
    height_cm: Mapped[float] = mapped_column(Float, default=165.0, comment="身高(cm)")
    weight_kg: Mapped[float] = mapped_column(Float, default=58.0, comment="体重(kg)")
    activity_level: Mapped[str] = mapped_column(
        String(20), default="light", comment="活动强度：sedentary/light/moderate/active"
    )
    goal: Mapped[str] = mapped_column(
        String(30), default="balanced", comment="目标：balanced/fat_loss/sugar_control/three_highs/pregnancy"
    )
    allergens: Mapped[str] = mapped_column(Text, default="[]", comment="过敏原列表 JSON")
    avoid_foods: Mapped[str] = mapped_column(Text, default="[]", comment="忌口食材列表 JSON")
    preferences: Mapped[str] = mapped_column(Text, default="[]", comment="口味偏好 JSON")
    profile_completed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", comment="是否已完成首次个人信息填写"
    )

    user: Mapped[User] = relationship(back_populates="profile")


class Meal(AuditMixin, Base):
    """一顿饭（含多条明细）。"""

    __tablename__ = "meals"
    __table_args__ = {"comment": "餐食记录表：一行代表一餐"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True, comment="所属用户ID"
    )
    meal_date: Mapped[date] = mapped_column(Date, index=True, comment="用餐日期")
    meal_type: Mapped[str] = mapped_column(
        String(20), default="lunch", comment="餐次：breakfast早餐/lunch午餐/dinner晚餐/snack其他"
    )
    source: Mapped[str] = mapped_column(
        String(20), default="recognition", comment="记录来源：recognition拍照识别/manual手动录入"
    )

    items: Mapped[list[MealItem]] = relationship(
        back_populates="meal", cascade="all, delete-orphan", lazy="selectin"
    )


class MealItem(AuditMixin, Base):
    """一道菜/一个食材的营养明细。"""

    __tablename__ = "meal_items"
    __table_args__ = {"comment": "餐食明细表：一餐下的每个食材及其营养"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    meal_id: Mapped[int] = mapped_column(
        ForeignKey("meals.id", ondelete="CASCADE"), index=True, comment="所属餐食ID"
    )
    name: Mapped[str] = mapped_column(String(50), comment="食材/菜品名称")
    category: Mapped[str | None] = mapped_column(
        String(20), nullable=True, comment="食材分类：谷薯/蔬果/肉蛋/其他"
    )
    weight_g: Mapped[float] = mapped_column(Float, default=0, comment="估算可食克重(g)")
    calories: Mapped[float] = mapped_column(Float, default=0, comment="热量(kcal)")
    protein_g: Mapped[float] = mapped_column(Float, default=0, comment="蛋白质(g)")
    fat_g: Mapped[float] = mapped_column(Float, default=0, comment="脂肪(g)")
    carbs_g: Mapped[float] = mapped_column(Float, default=0, comment="碳水化合物(g)")
    fiber_g: Mapped[float] = mapped_column(Float, default=0, comment="膳食纤维(g)")

    meal: Mapped[Meal] = relationship(back_populates="items")


class FridgeItem(AuditMixin, Base):
    """冰箱里的一件库存物品。"""

    __tablename__ = "fridge_items"
    __table_args__ = {"comment": "冰箱管家表：用户登记的库存物品"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True, comment="所属用户ID"
    )
    name: Mapped[str] = mapped_column(String(50), comment="物品名称")
    quantity: Mapped[str] = mapped_column(String(30), default="1 份", comment="数量描述，如「1 份」「500g」")
    location: Mapped[str] = mapped_column(
        String(10), default="冷藏", comment="存放位置：冷藏/冷冻/常温"
    )
    category: Mapped[str] = mapped_column(
        String(10), default="其他", comment="食材分类：谷薯/蔬果/肉蛋/豆奶/剩菜/其他"
    )
    expiry_date: Mapped[date | None] = mapped_column(
        Date, nullable=True, index=True, comment="保质期截止日期，NULL 表示未设置"
    )
    item_type: Mapped[str] = mapped_column(
        String(20), default="ingredient", comment="物品类型：ingredient食材/leftover剩菜熟食"
    )
    alias: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="别名")
    note: Mapped[str | None] = mapped_column(String(200), nullable=True, comment="备注")
    production_date: Mapped[date | None] = mapped_column(
        Date, nullable=True, comment="生产日期或放入冰箱日期"
    )
    shelf_life_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="保质天数或建议食用天数"
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), comment="入库时间"
    )


class Ingredient(AuditMixin, Base):
    """食材营养库：识别匹配的参照字典（只读参考数据，启动时全量载入内存）。

    营养值统一为「每 100g 可食部」，与 domain 层 Ingredient.per_100g 对应。
    """

    __tablename__ = "ingredients"
    __table_args__ = {"comment": "食材营养库：识别与营养换算的参照数据"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    name: Mapped[str] = mapped_column(
        String(50), unique=True, index=True, comment="食材标准名，如「番茄」"
    )
    aliases: Mapped[str] = mapped_column(
        Text, default="[]", comment="别名列表，JSON 数组字符串，如 [\"西红柿\",\"tomato\"]"
    )
    category: Mapped[str] = mapped_column(
        String(20), index=True,
        comment="分类：staple谷薯/vegetable_fruit蔬果/meat_egg肉蛋/other其他",
    )
    calories: Mapped[float] = mapped_column(Float, default=0, comment="每100g热量(kcal)")
    protein_g: Mapped[float] = mapped_column(Float, default=0, comment="每100g蛋白质(g)")
    fat_g: Mapped[float] = mapped_column(Float, default=0, comment="每100g脂肪(g)")
    carbs_g: Mapped[float] = mapped_column(Float, default=0, comment="每100g碳水化合物(g)")
    fiber_g: Mapped[float] = mapped_column(Float, default=0, comment="每100g膳食纤维(g)")
    unit_weight_g: Mapped[float] = mapped_column(
        Float, default=100, comment="一份参考重量(g)，识别未给出克重时用"
    )
    source: Mapped[str] = mapped_column(
        String(100), default="中国食物成分表 第6版", comment="数据来源"
    )


class Additive(AuditMixin, Base):
    """食品添加剂词典：食查查认配料时的参照数据（只读参考数据，启动时全量载入内存）。

    名称与功能类别取自 GB 2760-2024 的附表；风险等级是产品判断，标准里没有这一列，
    所以允许为空——空表示「未人工评级」，评分逻辑只对 高/中 两级扣分，不会误判。
    """

    __tablename__ = "additives"
    __table_args__ = {"comment": "食品添加剂词典：配料表识别的参照数据"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    name: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, comment="标准名称，如「山梨酸钾」"
    )
    aliases: Mapped[str] = mapped_column(
        Text, default="[]", comment="别名/俗称 JSON 数组，如 [\"山梨酸\"]"
    )
    category: Mapped[str] = mapped_column(
        String(32), index=True, comment="功能类别，如「防腐剂」「甜味剂」"
    )
    risk_level: Mapped[str | None] = mapped_column(
        String(8), nullable=True, comment="风险等级：低/中/高；NULL 表示未评级"
    )
    note: Mapped[str] = mapped_column(String(255), default="", comment="备注（使用范围或提示）")
    source: Mapped[str] = mapped_column(
        String(100), default="GB 2760-2024", comment="数据来源"
    )


class MealPlan(AuditMixin, Base):
    """个性化膳食方案主表（一日或一周）。"""

    __tablename__ = "meal_plans"
    __table_args__ = {"comment": "个性化膳食方案主表"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="所属用户ID"
    )
    plan_type: Mapped[str] = mapped_column(String(10), default="day", comment="day一日 / week一周")
    start_date: Mapped[date] = mapped_column(Date, index=True, comment="方案开始日期")
    goal: Mapped[str] = mapped_column(String(30), default="balanced", comment="生成时目标")
    target_json: Mapped[str] = mapped_column(Text, default="{}", comment="每日营养目标 JSON")
    summary_text: Mapped[str] = mapped_column(Text, default="", comment="方案总体建议")

    items: Mapped[list[MealPlanItem]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", lazy="selectin"
    )


class MealPlanItem(AuditMixin, Base):
    """膳食方案中的单日单餐。"""

    __tablename__ = "meal_plan_items"
    __table_args__ = {"comment": "个性化膳食方案餐次明细表"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("meal_plans.id", ondelete="CASCADE"), index=True, comment="所属方案ID"
    )
    day_index: Mapped[int] = mapped_column(Integer, default=1, comment="第几天（1~7）")
    meal_type: Mapped[str] = mapped_column(String(20), comment="breakfast/lunch/dinner/snack")
    dish_name: Mapped[str] = mapped_column(String(100), comment="菜品名称")
    ingredients_json: Mapped[str] = mapped_column(Text, default="[]", comment="主要食材列表 JSON")
    calories: Mapped[float] = mapped_column(Float, default=0, comment="估算热量(kcal)")
    protein_g: Mapped[float] = mapped_column(Float, default=0, comment="蛋白质(g)")
    fat_g: Mapped[float] = mapped_column(Float, default=0, comment="脂肪(g)")
    carbs_g: Mapped[float] = mapped_column(Float, default=0, comment="碳水(g)")
    tip: Mapped[str] = mapped_column(String(255), default="", comment="做法/搭配提示")

    plan: Mapped[MealPlan] = relationship(back_populates="items")


class WeeklyReport(AuditMixin, Base):
    """营养周报缓存/归档表。"""

    __tablename__ = "weekly_reports"
    __table_args__ = {"comment": "营养周报记录表"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="所属用户ID"
    )
    start_date: Mapped[date] = mapped_column(Date, index=True, comment="统计开始日期")
    end_date: Mapped[date] = mapped_column(Date, index=True, comment="统计结束日期")
    report_json: Mapped[str] = mapped_column(Text, default="{}", comment="周报结构化内容 JSON")


class AssistantSession(AuditMixin, Base):
    """助手会话：列表/标题/摘要；对话原文在 assistant_messages。"""

    __tablename__ = "assistant_sessions"
    __table_args__ = {"comment": "健康助手会话表"}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="会话ID")
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="所属用户ID"
    )
    title: Mapped[str] = mapped_column(String(80), default="新对话", comment="会话标题")
    summary: Mapped[str] = mapped_column(Text, default="", comment="窗口之外旧对话的滚动摘要")
    # 增量摘要游标：只摘要 id 大于此值的旧消息，避免每轮重复压缩同一批历史
    summarized_until_id: Mapped[int] = mapped_column(
        Integer, default=0, comment="已纳入摘要的最后一条消息ID，0 表示尚未摘要"
    )
    active_workflow: Mapped[str] = mapped_column(String(40), default="", comment="当前工作流")
    previous_workflow: Mapped[str] = mapped_column(String(40), default="", comment="上一轮工作流")


class AssistantMessage(AuditMixin, Base):
    """助手可见问答原文，供回放；不存 ToolMessage / RAG 片段。"""

    __tablename__ = "assistant_messages"
    __table_args__ = {"comment": "健康助手消息表"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    session_id: Mapped[str] = mapped_column(
        ForeignKey("assistant_sessions.id", ondelete="CASCADE"), index=True, comment="所属会话ID"
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="所属用户ID"
    )
    role: Mapped[str] = mapped_column(String(20), comment="user / assistant")
    content: Mapped[str] = mapped_column(Text, comment="可见文本")
    sources_json: Mapped[str] = mapped_column(Text, default="[]", comment="助手引用 JSON")


class UserMemory(AuditMixin, Base):
    """跨会话长期记忆条目：Hermes 式有界双通道（user / memory），支持多条 add/replace/remove。"""

    __tablename__ = "assistant_memories"
    __table_args__ = {"comment": "用户长期记忆条目表（有界双通道）"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="所属用户ID"
    )
    # target=user 放用户偏好/忌口（对应 Hermes USER.md）；target=memory 放 Agent 笔记/习惯（对应 MEMORY.md）
    target: Mapped[str] = mapped_column(String(20), default="memory", comment="user / memory")
    kind: Mapped[str] = mapped_column(String(40), default="other", comment="事实类别 taste / avoid / habit / other")
    content: Mapped[str] = mapped_column(String(1000), comment="事实内容")
    source_session_id: Mapped[str] = mapped_column(String(36), default="", comment="来源会话ID")
    status: Mapped[str] = mapped_column(String(20), default="active", comment="active / candidate / discarded")
    # source=explicit/manual 表示用户明确说过或亲手添加；inferred 表示模型推断，确认前不能当事实。
    source: Mapped[str] = mapped_column(String(20), default="explicit", comment="explicit / inferred / manual")
    sensitivity: Mapped[str] = mapped_column(String(20), default="preference", comment="preference / safety / health")


class UsageRecord(AuditMixin, Base):
    """功能使用记录：每次功能调用产出的结果快照，供历史记录回看。"""

    __tablename__ = "usage_records"
    __table_args__ = {"comment": "功能使用记录表：记录用户各功能的使用与生成结果"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, comment="所属用户ID"
    )
    feature_key: Mapped[str] = mapped_column(String(40), index=True, comment="功能标识，如 meal_recognize")
    feature_name: Mapped[str] = mapped_column(String(30), default="", comment="功能展示名称")
    title: Mapped[str] = mapped_column(String(120), default="", comment="本次使用记录标题")
    summary: Mapped[str] = mapped_column(String(500), default="", comment="一句话结果摘要")
    payload_json: Mapped[str] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), default="{}", comment="生成结果结构化 JSON"
    )


class TaskOutbox(AuditMixin, Base):
    """本地消息表：业务提交与 MQ 投递同事务，由 Relay 至少一次投递。"""

    __tablename__ = "task_outbox"
    __table_args__ = (
        Index("ix_task_outbox_status_retry_id", "status", "next_retry_at", "id"),
        {"comment": "异步任务本地消息表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    task_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, comment="消息 ID")
    exchange_name: Mapped[str] = mapped_column(String(100), default="", comment="交换机")
    routing_key: Mapped[str] = mapped_column(String(100), default="", index=True, comment="路由 key 兼任务类型")
    payload_json: Mapped[str] = mapped_column(
        Text().with_variant(MEDIUMTEXT(), "mysql"), default="{}", comment="消息内容 JSON"
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", comment="pending/sending/sent/failed/acked")
    attempts: Mapped[int] = mapped_column(Integer, default=0, comment="投递尝试次数")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="下次可投递时间")
    last_error: Mapped[str] = mapped_column(String(500), default="", comment="最近失败原因")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="发送成功时间")
    acked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="消费签收时间")
