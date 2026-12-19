from pipeline.edition_delivery_log import (
    FAILED,
    SENT,
    TELEGRAM,
    SQLiteEditionDeliveryLog,
    edition_fingerprint,
)


def edition():
    return {
        "edition_id": "20260829-2300-en",
        "edition_type": "WORLD_PULSE",
        "telegram": {
            "channel": "telegram",
            "text": "AROUND THE MAIN\nTest edition",
        },
    }


def test_fingerprint_is_deterministic():
    first = edition_fingerprint(edition())
    second = edition_fingerprint(edition())

    assert first
    assert first == second


def test_fingerprint_uses_edition_id():
    first = edition()

    second = edition()
    second["telegram"]["text"] = "DIFFERENT TEXT"

    assert edition_fingerprint(first) == (
        edition_fingerprint(second)
    )


def test_unknown_edition_has_empty_fingerprint():
    assert edition_fingerprint(None) == ""


def test_log_starts_empty(tmp_path):
    log = SQLiteEditionDeliveryLog(
        tmp_path / "edition.sqlite3"
    )

    assert not log.has_been_sent(
        edition(),
        TELEGRAM,
    )

    log.close()


def test_record_sent(tmp_path):
    log = SQLiteEditionDeliveryLog(
        tmp_path / "edition.sqlite3"
    )

    assert log.record_sent(
        edition(),
        TELEGRAM,
    )

    assert log.has_been_sent(
        edition(),
        TELEGRAM,
    )

    assert log.status(
        edition(),
        TELEGRAM,
    ) == SENT

    log.close()


def test_record_failed(tmp_path):
    log = SQLiteEditionDeliveryLog(
        tmp_path / "edition.sqlite3"
    )

    assert log.record_failed(
        edition(),
        TELEGRAM,
    )

    assert log.status(
        edition(),
        TELEGRAM,
    ) == FAILED

    assert not log.has_been_sent(
        edition(),
        TELEGRAM,
    )

    log.close()


def test_failed_can_become_sent(tmp_path):
    log = SQLiteEditionDeliveryLog(
        tmp_path / "edition.sqlite3"
    )

    log.record_failed(
        edition(),
        TELEGRAM,
    )

    log.record_sent(
        edition(),
        TELEGRAM,
    )

    assert log.status(
        edition(),
        TELEGRAM,
    ) == SENT

    log.close()


def test_state_survives_restart(tmp_path):
    path = tmp_path / "edition.sqlite3"

    first = SQLiteEditionDeliveryLog(path)

    first.record_sent(
        edition(),
        TELEGRAM,
    )

    first.close()

    second = SQLiteEditionDeliveryLog(path)

    assert second.has_been_sent(
        edition(),
        TELEGRAM,
    )

    second.close()


def test_invalid_channel_is_rejected(tmp_path):
    log = SQLiteEditionDeliveryLog(
        tmp_path / "edition.sqlite3"
    )

    assert not log.record_sent(
        edition(),
        "website",
    )

    assert log.status(
        edition(),
        "website",
    ) is None

    log.close()


def test_claim_page_attempt_is_atomic_and_does_not_overwrite_sent(tmp_path):
    path = tmp_path / "claim.sqlite3"
    first = SQLiteEditionDeliveryLog(path)
    second = SQLiteEditionDeliveryLog(path)
    identity = edition()

    assert first.claim_page_attempt(identity, TELEGRAM, 1)
    assert not second.claim_page_attempt(identity, TELEGRAM, 1)
    assert first.record_page_sent(identity, TELEGRAM, 1, 77)
    assert not second.claim_page_attempt(identity, TELEGRAM, 1)
    assert first.page_status(identity, TELEGRAM, 1) == SENT

    first.close()
    second.close()


def test_claim_page_attempt_allows_only_operator_confirmed_not_sent(tmp_path):
    log = SQLiteEditionDeliveryLog(tmp_path / "claim-not-sent.sqlite3")
    identity = edition()

    assert log.record_page_uncertain(identity, TELEGRAM, 2)
    assert log.resolve_page_uncertain(
        identity, TELEGRAM, 2, delivered=False
    )
    assert log.claim_page_attempt(identity, TELEGRAM, 2)
    assert not log.claim_page_attempt(identity, TELEGRAM, 2)
    assert log.page_status(identity, TELEGRAM, 2) == "UNKNOWN"

    log.close()


def test_record_page_uncertain_never_overwrites_sent(tmp_path):
    log = SQLiteEditionDeliveryLog(tmp_path / "uncertain-sent.sqlite3")
    identity = edition()

    assert log.record_page_sent(identity, TELEGRAM, 3, 123)
    assert not log.record_page_uncertain(identity, TELEGRAM, 3)
    assert log.page_status(identity, TELEGRAM, 3) == SENT

    log.close()


def test_record_page_uncertain_can_mark_operator_released_not_sent(tmp_path):
    log = SQLiteEditionDeliveryLog(tmp_path / "uncertain-not-sent.sqlite3")
    identity = edition()

    assert log.record_page_uncertain(identity, TELEGRAM, 4)
    assert log.resolve_page_uncertain(
        identity, TELEGRAM, 4, delivered=False
    )
    assert log.record_page_uncertain(identity, TELEGRAM, 4)
    assert log.page_status(identity, TELEGRAM, 4) == "UNKNOWN"

    log.close()
