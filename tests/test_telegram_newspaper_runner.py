from pathlib import Path

from pipeline.edition_delivery_log import (
    TELEGRAM_NEWSPAPER,
    SQLiteEditionDeliveryLog,
)
from pipeline.telegram_newspaper_runner import (
    newspaper_delivery_already_sent,
    publish_edition_newspaper_to_telegram,
)


def approved_manifest(tmp_path, edition_id):
    from tests.conftest import create_approved_manifest

    return create_approved_manifest(
        tmp_path,
        edition_id,
    )


def test_newspaper_delivery_sends_all_pages_and_records_sent(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-13-2000"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")

    pages = []
    for number in (1, 2, 3):
        path = tmp_path / f"page-{number:02d}.png"
        path.write_bytes(b"png")
        pages.append(path)

    calls = []

    def transport(*, chat_id, photo_path, caption):
        calls.append((chat_id, photo_path, caption))
        return {
            "ok": True,
            "result": {"message_id": 100 + len(calls)},
        }

    result = publish_edition_newspaper_to_telegram(
        edition_id,
        pages,
        edition_number=122,
        approval_manifest_path=manifest,
        transport=transport,
        chat_id="@aroundthemain",
        log=log,
    )

    assert result["status"] == "SENT"
    assert result["pages_total"] == 3
    assert result["message_ids"] == [101, 102, 103]
    assert len(calls) == 3
    assert calls[0][0] == "@aroundthemain"
    assert calls[0][2] == ""
    assert calls[1][2] == ""
    assert log.has_been_sent(
        {"edition_id": edition_id},
        TELEGRAM_NEWSPAPER,
    )
    assert newspaper_delivery_already_sent(
        edition_id,
        log=log,
    )

    log.close()


def test_newspaper_delivery_skips_already_sent(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-13-2001"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")
    log.record_sent(
        {"edition_id": edition_id},
        TELEGRAM_NEWSPAPER,
    )

    page = tmp_path / "page-01.png"
    page.write_bytes(b"png")

    calls = []

    def transport(**kwargs):
        calls.append(kwargs)
        return {"ok": True, "result": {"message_id": 1}}

    result = publish_edition_newspaper_to_telegram(
        edition_id,
        [page],
        edition_number=123,
        approval_manifest_path=manifest,
        transport=transport,
        chat_id="@aroundthemain",
        log=log,
    )

    assert result["status"] == "SKIPPED"
    assert result["reason"] == "ALREADY_SENT"
    assert calls == []

    log.close()


def test_newspaper_delivery_fails_without_pages(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-13-2002"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")

    result = publish_edition_newspaper_to_telegram(
        edition_id,
        [],
        edition_number=124,
        approval_manifest_path=manifest,
        transport=lambda **kwargs: {"ok": True},
        chat_id="@aroundthemain",
        log=log,
    )

    assert result["status"] == "FAILED"
    assert result["reason"] == "NO_NEWSPAPER_PAGES"

    log.close()



def test_newspaper_delivery_resumes_after_last_confirmed_page(tmp_path):
    """Resume after a definitive rejection; ambiguous 5xx is covered separately."""
    edition_id = "AROUND-THE-MAIN-EN-2026-09-14-0700"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")

    pages = []
    for number in (1, 2, 3):
        path = tmp_path / f"resume-page-{number:02d}.png"
        path.write_bytes(b"png")
        pages.append(path)

    first_calls = []

    def fail_on_second_page(*, chat_id, photo_path, caption):
        first_calls.append(Path(photo_path).name)
        if len(first_calls) == 2:
            return {"ok": False, "error": "Telegram HTTP 400"}
        return {
            "ok": True,
            "result": {"message_id": 200 + len(first_calls)},
        }

    first = publish_edition_newspaper_to_telegram(
        edition_id,
        pages,
        approval_manifest_path=manifest,
        transport=fail_on_second_page,
        chat_id="@aroundthemain",
        log=log,
    )

    assert first["status"] == "FAILED"
    assert first["page_number"] == 2
    assert log.page_has_been_sent(
        {"edition_id": edition_id},
        TELEGRAM_NEWSPAPER,
        1,
    )

    retry_calls = []

    def finish_remaining_pages(*, chat_id, photo_path, caption):
        retry_calls.append(Path(photo_path).name)
        return {
            "ok": True,
            "result": {"message_id": 300 + len(retry_calls)},
        }

    second = publish_edition_newspaper_to_telegram(
        edition_id,
        pages,
        approval_manifest_path=manifest,
        transport=finish_remaining_pages,
        chat_id="@aroundthemain",
        log=log,
    )

    assert second["status"] == "SENT"
    assert retry_calls == [
        "resume-page-02.png",
        "resume-page-03.png",
    ]
    assert log.has_been_sent(
        {"edition_id": edition_id},
        TELEGRAM_NEWSPAPER,
    )
    log.close()


def test_ambiguous_page_outcome_is_not_resent_automatically(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-14-1300"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")
    page = tmp_path / "ambiguous-page-01.png"
    page.write_bytes(b"png")
    calls = []

    def connection_lost(**kwargs):
        calls.append(kwargs)
        return {"ok": False, "error": "Remote end closed connection without response"}

    first = publish_edition_newspaper_to_telegram(
        edition_id, [page], approval_manifest_path=manifest,
        transport=connection_lost, chat_id="@aroundthemain", log=log,
    )
    assert first["status"] == "FAILED"
    assert log.page_status({"edition_id": edition_id}, TELEGRAM_NEWSPAPER, 1) == "UNKNOWN"

    second = publish_edition_newspaper_to_telegram(
        edition_id, [page], approval_manifest_path=manifest,
        transport=lambda **kwargs: calls.append(kwargs) or {"ok": True, "result": {"message_id": 999}},
        chat_id="@aroundthemain", log=log,
    )
    assert second["status"] == "REVIEW_REQUIRED"
    assert second["reason"] == "PAGE_DELIVERY_OUTCOME_UNKNOWN"
    assert len(calls) == 1
    log.close()


def test_operator_can_resolve_unknown_page_as_sent(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-14-1400"
    log = SQLiteEditionDeliveryLog(":memory:")
    identity = {"edition_id": edition_id}
    assert log.record_page_uncertain(identity, TELEGRAM_NEWSPAPER, 2)

    assert log.resolve_page_uncertain(
        identity,
        TELEGRAM_NEWSPAPER,
        2,
        delivered=True,
        message_id=456,
    )
    assert log.page_status(identity, TELEGRAM_NEWSPAPER, 2) == "SENT"
    assert log.page_has_been_sent(identity, TELEGRAM_NEWSPAPER, 2)
    assert not log.resolve_page_uncertain(
        identity,
        TELEGRAM_NEWSPAPER,
        2,
        delivered=False,
    )
    log.close()


def test_operator_can_resolve_unknown_page_as_not_sent(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-14-1500"
    log = SQLiteEditionDeliveryLog(":memory:")
    identity = {"edition_id": edition_id}
    assert log.record_page_uncertain(identity, TELEGRAM_NEWSPAPER, 3)

    assert log.resolve_page_uncertain(
        identity,
        TELEGRAM_NEWSPAPER,
        3,
        delivered=False,
    )
    assert log.page_status(identity, TELEGRAM_NEWSPAPER, 3) == "NOT_SENT"
    assert not log.page_has_been_sent(identity, TELEGRAM_NEWSPAPER, 3)
    log.close()


def test_unknown_page_cannot_be_resolved_without_unknown_state():
    log = SQLiteEditionDeliveryLog(":memory:")
    identity = {"edition_id": "AROUND-THE-MAIN-EN-2026-09-14-1600"}
    assert not log.resolve_page_uncertain(
        identity,
        TELEGRAM_NEWSPAPER,
        1,
        delivered=True,
    )
    log.close()


def test_http_5xx_outcome_is_not_retried_automatically(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-14-1700"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")
    page = tmp_path / "server-error-page-01.png"
    page.write_bytes(b"png")
    calls = []

    def server_error(**kwargs):
        calls.append(kwargs)
        return {"ok": False, "error": "Telegram HTTP 500"}

    first = publish_edition_newspaper_to_telegram(
        edition_id, [page], approval_manifest_path=manifest,
        transport=server_error, chat_id="@aroundthemain", log=log,
    )
    assert first["status"] == "FAILED"
    assert log.page_status(
        {"edition_id": edition_id}, TELEGRAM_NEWSPAPER, 1
    ) == "UNKNOWN"

    second = publish_edition_newspaper_to_telegram(
        edition_id, [page], approval_manifest_path=manifest,
        transport=lambda **kwargs: calls.append(kwargs) or {
            "ok": True, "result": {"message_id": 888}
        },
        chat_id="@aroundthemain", log=log,
    )
    assert second["status"] == "REVIEW_REQUIRED"
    assert len(calls) == 1
    log.close()



def test_process_interruption_after_request_start_requires_manual_review(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-14-1800"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")
    page = tmp_path / "interrupted-page-01.png"
    page.write_bytes(b"png")
    calls = []

    def interrupted_transport(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("simulated process interruption")

    try:
        publish_edition_newspaper_to_telegram(
            edition_id, [page], approval_manifest_path=manifest,
            transport=interrupted_transport, chat_id="@aroundthemain", log=log,
        )
        assert False, "transport interruption should propagate"
    except RuntimeError as exc:
        assert "simulated process interruption" in str(exc)

    assert log.page_status(
        {"edition_id": edition_id}, TELEGRAM_NEWSPAPER, 1
    ) == "UNKNOWN"

    retry = publish_edition_newspaper_to_telegram(
        edition_id, [page], approval_manifest_path=manifest,
        transport=lambda **kwargs: calls.append(kwargs) or {
            "ok": True, "result": {"message_id": 1001}
        },
        chat_id="@aroundthemain", log=log,
    )
    assert retry["status"] == "REVIEW_REQUIRED"
    assert len(calls) == 1
    log.close()



def test_http_408_outcome_is_ambiguous(tmp_path):
    edition_id = "AROUND-THE-MAIN-EN-2026-09-14-1900"
    manifest = approved_manifest(tmp_path, edition_id)
    log = SQLiteEditionDeliveryLog(":memory:")
    page = tmp_path / "request-timeout-page-01.png"
    page.write_bytes(b"png")
    calls = []

    first = publish_edition_newspaper_to_telegram(
        edition_id, [page], approval_manifest_path=manifest,
        transport=lambda **kwargs: calls.append(kwargs) or {
            "ok": False, "error": "Telegram HTTP 408"
        },
        chat_id="@aroundthemain", log=log,
    )
    assert first["status"] == "FAILED"
    assert log.page_status(
        {"edition_id": edition_id}, TELEGRAM_NEWSPAPER, 1
    ) == "UNKNOWN"

    second = publish_edition_newspaper_to_telegram(
        edition_id, [page], approval_manifest_path=manifest,
        transport=lambda **kwargs: calls.append(kwargs) or {
            "ok": True, "result": {"message_id": 1002}
        },
        chat_id="@aroundthemain", log=log,
    )
    assert second["status"] == "REVIEW_REQUIRED"
    assert len(calls) == 1
    log.close()
