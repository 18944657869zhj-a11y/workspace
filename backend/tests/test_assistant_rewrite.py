from app.agents.understanding.rewrite import needs_rewrite, rewrite_packed_user, rewrite_user_turn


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


def test_anaphoric_delete_needs_rewrite_even_when_rule_route_hits() -> None:
    # 回归：「把他删了」规则能路由到冰箱，但对象名在上文，必须改写补全。
    history = [
        {"role": "user", "content": "冰箱里有什么临期的"},
        {
            "role": "assistant",
            "content": "青草蛋糕还有2天就到期了，需要我对临期食材做其他操作吗？",
        },
    ]
    assert needs_rewrite("把他删了", history) is True
    assert needs_rewrite("把它删了", history) is True
    # 已带对象名的完整指令不再改写，避免模型改动专名。
    assert needs_rewrite("把青草蛋糕删了", history) is False


def test_anaphoric_delete_rewrites_to_full_command(monkeypatch) -> None:
    from app.agents.understanding.rewrite import RewriteOut

    history = [
        {"role": "user", "content": "冰箱里有什么临期的"},
        {"role": "assistant", "content": "青草蛋糕还有2天就到期了，需要对它做其他操作吗？"},
    ]

    monkeypatch.setattr(
        "app.agents.understanding.rewrite.invoke_structured",
        lambda *a, **k: RewriteOut(rewritten="把冰箱里的青草蛋糕删了", changed=True),
    )
    assert rewrite_user_turn(history, "把他删了") == "把冰箱里的青草蛋糕删了"


def test_rewrite_uses_model_and_keeps_original_on_failure(monkeypatch) -> None:
    history = [{"role": "user", "content": "我想改体重"}]

    from app.agents.understanding.rewrite import RewriteOut

    monkeypatch.setattr(
        "app.agents.understanding.rewrite.invoke_structured",
        lambda *a, **k: RewriteOut(rewritten="把健康档案里的体重改成56.5kg", changed=True),
    )
    assert rewrite_user_turn(history, "改成56.5") == "把健康档案里的体重改成56.5kg"

    def boom(*_a, **_k):
        raise RuntimeError("llm down")

    monkeypatch.setattr("app.agents.understanding.rewrite.invoke_structured", boom)
    assert rewrite_user_turn(history, "改成56.5") == "改成56.5"


def test_rewrite_respects_changed_flag_and_keeps_ingredient_name(monkeypatch) -> None:
    # 回归：截图里小模型把「蛋糕」改写成「冰箱里没有过期食材。」却标 changed=false。
    history = [
        {"role": "user", "content": "冰箱里有什么临期的?"},
        {"role": "assistant", "content": "你的冰箱目前是空的，可以告诉我你想添加的食材。"},
    ]
    from app.agents.understanding.rewrite import RewriteOut

    monkeypatch.setattr(
        "app.agents.understanding.rewrite.invoke_structured",
        lambda *a, **k: RewriteOut(rewritten="冰箱里没有过期食材。", changed=False),
    )
    assert rewrite_user_turn(history, "蛋糕") == "蛋糕"

    # changed=true 但丢掉食材名同样拒绝，回落原话。
    monkeypatch.setattr(
        "app.agents.understanding.rewrite.invoke_structured",
        lambda *a, **k: RewriteOut(rewritten="冰箱是空的。", changed=True),
    )
    assert rewrite_user_turn(history, "蛋糕") == "蛋糕"

    # 正常补全保留名字时采用改写。
    monkeypatch.setattr(
        "app.agents.understanding.rewrite.invoke_structured",
        lambda *a, **k: RewriteOut(rewritten="把蛋糕加入冰箱", changed=True),
    )
    assert rewrite_user_turn(history, "蛋糕") == "把蛋糕加入冰箱"


def test_rewrite_packed_user_only_changes_last_user_message(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.agents.understanding.rewrite.rewrite_user_turn",
        lambda history, text: "把健康档案里的体重改成56.5kg",
    )
    packed = [
        {"role": "system", "content": "今天"},
        {"role": "user", "content": "改成56.5"},
    ]
    out = rewrite_packed_user(packed, [{"role": "user", "content": "我想改体重"}])
    assert out[-1]["content"] == "把健康档案里的体重改成56.5kg"
    assert packed[-1]["content"] == "改成56.5"
