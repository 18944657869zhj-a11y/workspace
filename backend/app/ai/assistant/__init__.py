"""健康助手 AI：意图路由 + 技能注册表。"""


def run_assistant(**kwargs):
    from app.ai.assistant.graph import run_assistant as _run

    return _run(**kwargs)
