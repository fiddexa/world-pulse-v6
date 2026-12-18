from pipeline import mobile_telegram_production as production


def test_telegram_429_retries_even_without_retry_after(monkeypatch):
    responses = iter([
        {"ok": False, "error": "Telegram HTTP 429", "response": ""},
        {"ok": True, "result": {"message_id": 10}},
    ])
    waits = []

    monkeypatch.setattr(
        production,
        "_telegram_send_photo",
        lambda **kwargs: next(responses),
    )
    monkeypatch.setattr(production.time, "sleep", waits.append)

    result = production._retry_photo_transport(
        chat_id="@test",
        photo_path="page.png",
        caption="",
    )

    assert result["ok"] is True
    assert waits == [2]


def test_telegram_retry_after_is_honored(monkeypatch):
    responses = iter([
        {
            "ok": False,
            "error": "Telegram HTTP 429",
            "response": '{"parameters":{"retry_after":4}}',
        },
        {"ok": True, "result": {"message_id": 11}},
    ])
    waits = []

    monkeypatch.setattr(
        production,
        "_telegram_send_photo",
        lambda **kwargs: next(responses),
    )
    monkeypatch.setattr(production.time, "sleep", waits.append)

    result = production._retry_photo_transport(
        chat_id="@test",
        photo_path="page.png",
        caption="",
    )

    assert result["ok"] is True
    assert waits == [5]


def test_ambiguous_network_timeout_is_not_retried(monkeypatch):
    calls = []
    waits = []

    def timeout(**kwargs):
        calls.append(kwargs)
        return {"ok": False, "error": "timed out"}

    monkeypatch.setattr(production, "_telegram_send_photo", timeout)
    monkeypatch.setattr(production.time, "sleep", waits.append)

    result = production._retry_photo_transport(
        chat_id="@test",
        photo_path="page.png",
        caption="",
    )

    assert result["ok"] is False
    assert len(calls) == 1
    assert waits == []
