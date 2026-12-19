from datetime import datetime
from zoneinfo import ZoneInfo

from pipeline import mobile_telegram_production as production
from pipeline.edition_memory import COMPLETED, FAILED, RUNNING, EditionMemory


EDITION_ID = "AROUND-THE-MAIN-EN-2026-09-13-0700"
RESOLVED = {
    "edition_id": EDITION_ID,
    "edition_date": "2026-09-13",
    "edition_time": "07:00",
}
NOW = datetime(2026, 9, 13, 7, 5, tzinfo=ZoneInfo("America/New_York"))


def memory_factory(monkeypatch, tmp_path):
    db_path = tmp_path / "edition-memory.sqlite3"
    monkeypatch.setattr(
        production,
        "EditionMemory",
        lambda: EditionMemory(db_path),
    )
    return db_path


def test_release_marks_successful_delivery_completed(monkeypatch, tmp_path):
    db_path = memory_factory(monkeypatch, tmp_path)
    monkeypatch.setattr(
        production,
        "newspaper_delivery_already_sent",
        lambda edition_id: False,
    )
    monkeypatch.setattr(
        production,
        "_run_mobile_telegram_release",
        lambda **kwargs: {"status": "SENT", "edition_id": EDITION_ID},
    )

    result = production.run_mobile_telegram_release(
        current_time=NOW,
        resolved=RESOLVED,
    )

    memory = EditionMemory(db_path)
    assert result["status"] == "SENT"
    assert memory.status(EDITION_ID) == COMPLETED
    memory.close()


def test_release_marks_unsuccessful_attempt_failed_and_retryable(
    monkeypatch, tmp_path
):
    db_path = memory_factory(monkeypatch, tmp_path)
    monkeypatch.setattr(
        production,
        "newspaper_delivery_already_sent",
        lambda edition_id: False,
    )
    monkeypatch.setattr(
        production,
        "_run_mobile_telegram_release",
        lambda **kwargs: {"status": "NOT_CONFIGURED", "edition_id": EDITION_ID},
    )

    result = production.run_mobile_telegram_release(
        current_time=NOW,
        resolved=RESOLVED,
    )

    memory = EditionMemory(db_path)
    assert result["status"] == "NOT_CONFIGURED"
    assert memory.status(EDITION_ID) == FAILED
    assert memory.start(EDITION_ID) is True
    assert memory.status(EDITION_ID) == RUNNING
    memory.close()


def test_recent_running_release_is_not_started_twice(monkeypatch, tmp_path):
    db_path = memory_factory(monkeypatch, tmp_path)
    initial = EditionMemory(db_path)
    assert initial.start(EDITION_ID) is True
    initial.close()

    monkeypatch.setattr(
        production,
        "newspaper_delivery_already_sent",
        lambda edition_id: False,
    )
    called = []
    monkeypatch.setattr(
        production,
        "_run_mobile_telegram_release",
        lambda **kwargs: called.append(kwargs) or {"status": "SENT"},
    )

    result = production.run_mobile_telegram_release(
        current_time=NOW,
        resolved=RESOLVED,
    )

    assert result["reason"] == "EDITION_RUNNING"
    assert called == []


def test_already_delivered_edition_repairs_memory_state(monkeypatch, tmp_path):
    db_path = memory_factory(monkeypatch, tmp_path)
    monkeypatch.setattr(
        production,
        "newspaper_delivery_already_sent",
        lambda edition_id: True,
    )
    called = []
    monkeypatch.setattr(
        production,
        "_run_mobile_telegram_release",
        lambda **kwargs: called.append(kwargs) or {"status": "SENT"},
    )

    result = production.run_mobile_telegram_release(
        current_time=NOW,
        resolved=RESOLVED,
    )

    memory = EditionMemory(db_path)
    assert result["reason"] == "ALREADY_SENT"
    assert memory.status(EDITION_ID) == COMPLETED
    assert called == []
    memory.close()


def test_dry_run_does_not_open_or_mutate_execution_memory(monkeypatch):
    def forbidden_memory():
        raise AssertionError("dry run must not touch persistent execution state")

    monkeypatch.setattr(production, "EditionMemory", forbidden_memory)
    calls = []
    monkeypatch.setattr(
        production,
        "_run_mobile_telegram_release",
        lambda **kwargs: calls.append(kwargs) or {"status": "DRY_RUN"},
    )

    result = production.run_mobile_telegram_release(
        current_time=NOW,
        resolved=RESOLVED,
        dry_run=True,
    )

    assert result["status"] == "DRY_RUN"
    assert calls[0]["dry_run"] is True
