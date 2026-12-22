from app.agents.rewrite import needs_rewrite, rewrite_packed_user, rewrite_user_turn


def test_complete_weight_command_skips_rewrite() -> None:
    assert needs_rewrite("把体重改成56.5") is False
    assert needs_rewrite("冰箱里有什么临期的") is False
    assert needs_rewrite("你好") is False


def test_followup_without_domain_needs_rewrite() -> None:
    history = [
        {"role": "user", "content": "我想改档案体重"},
        {"role": "assistant", "content": "你想改成多少？"},
    ]
    assert needs_rewrite("改成56.5", history) is True
    assert needs_rewrite("那个呢", history) is True


def test_rewrite_uses_model_and_keeps_original_on_failure(monkeypatch) -> None:
    history = [{"role": "user", "content": "我想改体重"}]

    from app.agents.rewrite import RewriteOut

    monkeypatch.setattr(
        "app.agents.rewrite.invoke_structured",
        lambda *a, **k: RewriteOut(rewritten="把健康档案里的体重改成56.5kg", changed=True),
    )
    assert rewrite_user_turn(history, "改成56.5") == "把健康档案里的体重改成56.5kg"

    def boom(*_a, **_k):
        raise RuntimeError("llm down")

    monkeypatch.setattr("app.agents.rewrite.invoke_structured", boom)
    assert rewrite_user_turn(history, "改成56.5") == "改成56.5"


def test_rewrite_packed_user_only_changes_last_user_message(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.agents.rewrite.rewrite_user_turn",
        lambda history, text: "把健康档案里的体重改成56.5kg",
    )
    packed = [
        {"role": "system", "content": "今天"},
        {"role": "user", "content": "改成56.5"},
    ]
    out = rewrite_packed_user(packed, [{"role": "user", "content": "我想改体重"}])
    assert out[-1]["content"] == "把健康档案里的体重改成56.5kg"
    assert packed[-1]["content"] == "改成56.5"
