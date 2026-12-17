from __future__ import annotations

from typing import Any

from app.ai.assistant.skills.base import SkillContext, SkillReply


class FridgeStatusSkill:
    id = "fridge_status"
    description = "冰箱临期与库存摘要"

    def run(self, ctx: SkillContext) -> SkillReply:
        fetch = (ctx.hooks or {}).get("fridge_alerts")
        if fetch is None:
            return SkillReply(text="暂时读不到冰箱数据，请稍后再试。", intent=self.id)
        data: dict[str, Any] = fetch()
        alerts = data.get("alerts") or []
        if not alerts:
            return SkillReply(
                text="冰箱里暂时没有临期或过期物品，继续保持就好。",
                intent=self.id,
                meta={"count": 0},
            )
        lines = [f"共有 {data.get('count', len(alerts))} 件需要留意："]
        for item in alerts[:8]:
            state = item.get("state")
            label = {"expired": "已过期", "expiring": "临期", "soon": "即将到期"}.get(state, state)
            days = item.get("days_left")
            day_txt = f"剩 {days} 天" if isinstance(days, int) and days >= 0 else (
                f"已过期 {abs(days)} 天" if isinstance(days, int) else "未设置保质期"
            )
            lines.append(f"· {item.get('name')}（{label}，{day_txt}，{item.get('location') or '位置未知'}）")
        if len(alerts) > 8:
            lines.append(f"……还有 {len(alerts) - 8} 件，可打开冰箱管家查看全部。")
        return SkillReply(text="\n".join(lines), intent=self.id, meta={"count": len(alerts)})
