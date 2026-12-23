"""
AROUND THE MAIN - Mobile-only autonomous Telegram production.

Production path:
COLLECT -> EDITORIAL -> MOBILE -> APPROVAL/QC -> TELEGRAM

Audio is intentionally excluded from this production path.
Full Edition is intentionally excluded from this production path.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pipeline.edition_approval import (
    APPROVAL_APPROVED,
    get_edition_approval_status,
)
from pipeline.edition_id import DEFAULT_TIMEZONE
from pipeline.edition_memory import (
    COMPLETED,
    RUNNING,
    EditionMemory,
)
from pipeline.production_retention import (
    cleanup_production_state,
)
from pipeline.edition_preview import approve_edition_preview
from pipeline.edition_slot_resolver import resolve_edition_slot
from pipeline.mobile_renderer import render_mobile_edition
from pipeline.market_data import fetch_market_snapshot
from pipeline.production_job import run_production_job
from pipeline.telegram_newspaper_runner import (
    _telegram_send_photo,
    newspaper_delivery_already_sent,
    publish_edition_newspaper_to_telegram,
)


TIMEZONE = ZoneInfo(DEFAULT_TIMEZONE)

DATA_ROOT = Path("data")
EDITION_ARCHIVE_ROOT = DATA_ROOT / "editions"
MOBILE_OUTPUT_ROOT = DATA_ROOT / "newspaper"
APPROVAL_ROOT = DATA_ROOT / "previews" / "mobile-production"

POLL_SECONDS = 30
MAX_CATCHUP_HOURS = 12

TELEGRAM_TOKEN_ENV = "TELEGRAM_BOT_TOKEN"
TELEGRAM_CHAT_ENV = "TELEGRAM_CHAT_ID"


def _safe_id(value: str) -> str:
    return (
        re.sub(
            r"[^A-Za-z0-9._-]+",
            "_",
            str(value or ""),
        )
        .strip("._")
        or "edition"
    )


def _now() -> datetime:
    return datetime.now(TIMEZONE)


def _edition_slot_datetime(resolved: dict) -> datetime:
    return datetime.fromisoformat(
        f'{resolved["edition_date"]}T{resolved["edition_time"]}'
    ).replace(tzinfo=TIMEZONE)


def get_due_edition_slots(
    current_time: datetime,
    *,
    language: str = "en",
) -> list[dict]:
    """
    Return publication slots that are already due.

    The watchdog considers due slots for the current day and also
    the previous day's final slot while it remains inside the configured
    catch-up window. Future and expired slots are excluded. Results are
    returned in chronological order.
    """
    from datetime import timedelta

    current_time = current_time.astimezone(TIMEZONE)

    slot_times = (
        "07:00",
        "13:00",
        "20:00",
    )

    candidates = []

    for slot_time in slot_times:
        slot_datetime = datetime.fromisoformat(
            f"{current_time.date()}T{slot_time}"
        ).replace(tzinfo=TIMEZONE)

        if slot_datetime <= current_time:
            resolved = resolve_edition_slot(
                slot_datetime,
                language=language,
            )
            candidates.append(resolved)

    previous_date = current_time.date() - timedelta(days=1)
    previous_evening = datetime.fromisoformat(
        f"{previous_date}T20:00"
    ).replace(tzinfo=TIMEZONE)
    previous_slot_age = (
        current_time - previous_evening
    ).total_seconds() / 3600

    # Keep the prior evening edition eligible for the full catch-up
    # window, including the hour after today's 07:00 slot begins.
    if 0 <= previous_slot_age <= MAX_CATCHUP_HOURS:
        resolved = resolve_edition_slot(
            previous_evening,
            language=language,
        )
        candidates.insert(0, resolved)

    unique = {}

    for resolved in candidates:
        unique[resolved["edition_id"]] = resolved

    return sorted(
        unique.values(),
        key=lambda item: (
            item["edition_date"],
            item["edition_time"],
        ),
    )


def _edition_json_path(edition_id: str) -> Path:
    return (
        EDITION_ARCHIVE_ROOT
        / f"{_safe_id(edition_id)}.json"
    )


def _mobile_root(edition_id: str) -> Path:
    return (
        MOBILE_OUTPUT_ROOT
        / _safe_id(edition_id)
        / "mobile"
    )


def _approval_dir(edition_id: str) -> Path:
    return (
        APPROVAL_ROOT
        / _safe_id(edition_id)
    )


def _approval_manifest(edition_id: str) -> Path:
    return (
        _approval_dir(edition_id)
        / "manifest.json"
    )


def _save_edition(edition: dict) -> Path:
    EDITION_ARCHIVE_ROOT.mkdir(
        parents=True,
        exist_ok=True,
    )

    edition_id = str(
        edition.get("edition_id") or ""
    ).strip()

    path = _edition_json_path(edition_id)

    path.write_text(
        json.dumps(
            edition,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return path


def _load_saved_edition(edition_id: str) -> dict | None:
    path = _edition_json_path(edition_id)

    if not path.is_file():
        return None

    try:
        value = json.loads(
            path.read_text(
                encoding="utf-8"
            )
        )
    except (
        OSError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ):
        return None

    return value if isinstance(value, dict) else None


def _write_pending_manifest(
    edition: dict,
    pages: list[Path],
    mobile_root: Path,
) -> Path:
    edition_id = str(
        edition.get("edition_id") or ""
    ).strip()

    approval_dir = _approval_dir(edition_id)
    approval_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    manifest = {
        "edition_id": edition_id,
        "edition_year": int(
            edition.get("edition_year") or 0
        ),
        "edition_number": int(
            edition.get("edition_number") or 0
        ),
        "edition_label": str(
            edition.get("edition_label") or ""
        ),
        "event_count": len(
            (
                edition.get("mobile_audio") or {}
            ).get("events") or []
        ),
        "approval_status": "PENDING",
        "full_edition": {
            "source": "NOT_RENDERED_MOBILE_ONLY"
        },
        "mobile_edition": {
            "source": str(mobile_root),
            "file": str(
                mobile_root / "mobile.png"
            ),
            "pages": [
                str(path)
                for path in pages
            ],
        },
    }

    path = _approval_manifest(edition_id)

    path.write_text(
        json.dumps(
            manifest,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return path


def _ensure_mobile_preview_approved(
    edition: dict,
    pages: list[Path],
    mobile_root: Path,
) -> str | None:
    """Create or resume the automatic mobile-preview approval step.

    A crash after writing a PENDING manifest but before approval must not
    leave the edition permanently blocked on every subsequent run.
    Explicitly REJECTED manifests remain rejected.
    """
    edition_id = str(edition.get("edition_id") or "").strip()
    manifest_path = _approval_manifest(edition_id)

    if not manifest_path.is_file():
        _write_pending_manifest(edition, pages, mobile_root)

    approval = get_edition_approval_status(edition_id, manifest_path)

    if approval == "PENDING":
        approve_edition_preview(_approval_dir(edition_id))
        approval = get_edition_approval_status(edition_id, manifest_path)

    return approval


def _retry_photo_transport(
    *,
    chat_id,
    photo_path,
    caption="",
):
    """
    Retry only explicit Telegram rate limits (HTTP 429).

    HTTP 5xx responses and network failures are not retried because the
    server may have accepted the upload before the response was lost.
    The caller records those outcomes as UNKNOWN for operator review.
    """
    max_attempts = 5
    for attempt in range(1, max_attempts + 1):
        response = _telegram_send_photo(
            chat_id=chat_id,
            photo_path=photo_path,
            caption=caption,
        )

        if (
            isinstance(response, dict)
            and response.get("ok") is True
        ):
            return response

        raw = (
            response.get("response", "")
            if isinstance(response, dict)
            else ""
        )
        retry_after = None
        if isinstance(raw, str) and raw:
            try:
                payload = json.loads(raw)
                retry_after = (
                    payload.get("parameters", {}).get("retry_after")
                )
            except (TypeError, ValueError, json.JSONDecodeError):
                retry_after = None

        error = (
            str(response.get("error", ""))
            if isinstance(response, dict)
            else ""
        )
        retryable = (
            retry_after is not None
            or error.startswith("Telegram HTTP 429")
        )

        if not retryable or attempt >= max_attempts:
            return response

        if retry_after is not None:
            try:
                wait_seconds = max(1, int(retry_after)) + 1
            except (TypeError, ValueError):
                wait_seconds = min(60, 2 ** attempt)
        else:
            wait_seconds = min(60, 2 ** attempt)

        print(
            "Telegram transient error:",
            error or "rate limited",
            f"waiting {wait_seconds}s",
            f"(attempt {attempt}/{max_attempts})",
        )
        time.sleep(wait_seconds)

    return {
        "ok": False,
        "error": "TELEGRAM_RETRY_LIMIT_EXCEEDED",
    }


def _run_mobile_telegram_release(
    *,
    current_time: datetime | None = None,
    resolved: dict | None = None,
    language: str = "en",
    timeout: int = 20,
    dry_run: bool = False,
) -> dict:
    """
    Run one Mobile-only production release.

    Audio is never generated.
    Full Edition is never rendered.
    """

    current_time = (
        current_time
        if current_time is not None
        else _now()
    )

    if resolved is None:
        resolved = resolve_edition_slot(
            current_time,
            language=language,
        )

    edition_id = resolved["edition_id"]

    slot_time = _edition_slot_datetime(
        resolved
    )

    age_hours = (
        current_time.astimezone(TIMEZONE)
        - slot_time
    ).total_seconds() / 3600

    if age_hours < 0:
        return {
            "status": "SKIPPED",
            "edition_id": edition_id,
            "reason": "SLOT_NOT_ACTIVE",
        }

    if age_hours > MAX_CATCHUP_HOURS:
        return {
            "status": "SKIPPED",
            "edition_id": edition_id,
            "reason": "SLOT_TOO_OLD",
        }

    if newspaper_delivery_already_sent(
        edition_id
    ):
        return {
            "status": "SKIPPED",
            "edition_id": edition_id,
            "reason": "ALREADY_SENT",
        }

    print(
        "=== MOBILE PRODUCTION ==="
    )
    print("EDITION ID:", edition_id)
    print(
        "DATE:",
        resolved["edition_date"],
    )
    print(
        "TIME:",
        resolved["edition_time"],
    )
    edition = _load_saved_edition(
        edition_id
    )

    if edition is None:
        if dry_run:
            return {
                "status": "DRY_RUN",
                "edition_id": edition_id,
                "reason": "WOULD_RUN_PRODUCTION",
            }

        # Build the edition for the selected publication slot, not
        # for the watchdog's wall-clock time. The watchdog may run
        # several minutes after a slot or catch up an earlier slot.
        production = run_production_job(
            current_time=slot_time,
            language=language,
            timeout=timeout,
            manage_edition_memory=False,
        )

        if production.get("status") != "COMPLETED":
            return production

        edition = production.get("edition")

        if not isinstance(
            edition,
            dict,
        ):
            return {
                "status": "FAILED",
                "edition_id": edition_id,
                "reason": "EDITION_NOT_RETURNED",
            }

        generated_edition_id = str(
            production.get("edition_id")
            or edition.get("edition_id")
            or ""
        ).strip()
        if generated_edition_id != edition_id:
            return {
                "status": "FAILED",
                "edition_id": edition_id,
                "generated_edition_id": generated_edition_id,
                "reason": "GENERATED_EDITION_SLOT_MISMATCH",
            }

        edition["publication_date"] = (
            production["edition_date"]
        )
        edition["edition_time"] = (
            production["edition_time"]
        )
        edition["edition_year"] = (
            production["edition_year"]
        )
        edition["edition_number"] = (
            production["edition_number"]
        )
        edition["edition_label"] = (
            production["edition_label"]
        )

        market_snapshot = fetch_market_snapshot(
            timeout=15,
        )

        edition["market_snapshot"] = (
            market_snapshot
        )

        print(
            "MARKET SNAPSHOT:",
            market_snapshot.get("provider"),
        )
        print(
            "MARKET FETCHED AT:",
            market_snapshot.get("fetched_at"),
        )
        print(
            "MARKET QUOTES:",
            len(
                market_snapshot.get("quotes") or {}
            ),
        )

        archive_path = _save_edition(
            edition
        )

        print(
            "EDITION ARCHIVED:",
            archive_path,
        )

    mobile_root = _mobile_root(
        edition_id
    )

    mobile_root.mkdir(
        parents=True,
        exist_ok=True,
    )

    pages = sorted(
        mobile_root.glob("page-*.png")
    )

    if not pages:
        if dry_run:
            return {
                "status": "DRY_RUN",
                "edition_id": edition_id,
                "reason": "WOULD_RENDER_MOBILE",
            }

        render_mobile_edition(
            edition,
            mobile_root / "mobile.png",
        )

        pages = sorted(
            mobile_root.glob("page-*.png")
        )

    if not pages:
        return {
            "status": "FAILED",
            "edition_id": edition_id,
            "reason": "NO_MOBILE_PAGES",
        }

    if not all(
        page.is_file()
        and page.stat().st_size > 0
        for page in pages
    ):
        return {
            "status": "FAILED",
            "edition_id": edition_id,
            "reason": "INVALID_MOBILE_PAGE",
        }

    manifest_path = _approval_manifest(
        edition_id
    )

    if not manifest_path.is_file() and dry_run:
        return {
            "status": "DRY_RUN",
            "edition_id": edition_id,
            "reason": "WOULD_APPROVE_MOBILE",
        }

    approval = _ensure_mobile_preview_approved(
        edition,
        pages,
        mobile_root,
    )

    if approval != APPROVAL_APPROVED:
        return {
            "status": "FAILED",
            "edition_id": edition_id,
            "reason": "APPROVAL_NOT_APPROVED",
            "approval_status": approval,
        }

    if dry_run:
        return {
            "status": "DRY_RUN",
            "edition_id": edition_id,
            "edition_number": edition.get(
                "edition_number"
            ),
            "page_count": len(pages),
            "approval_status": approval,
        }

    token = os.getenv(
        TELEGRAM_TOKEN_ENV,
        "",
    ).strip()

    chat_id = os.getenv(
        TELEGRAM_CHAT_ENV,
        "",
    ).strip()

    if not token or not chat_id:
        return {
            "status": "NOT_CONFIGURED",
            "edition_id": edition_id,
        }

    delivery = publish_edition_newspaper_to_telegram(
        edition_id,
        pages,
        edition_number=edition.get(
            "edition_number"
        ),
        approval_manifest_path=manifest_path,
        transport=_retry_photo_transport,
        chat_id=chat_id,
    )

    if delivery.get("status") == "SENT":
        retention = cleanup_production_state()
        print(
            "PRODUCTION RETENTION:",
            retention,
        )

    return {
        "status": delivery.get(
            "status",
            "FAILED",
        ),
        "edition_id": edition_id,
        "edition_number": edition.get(
            "edition_number"
        ),
        "page_count": len(pages),
        "delivery": delivery,
    }



def run_mobile_telegram_release(
    *,
    current_time: datetime | None = None,
    resolved: dict | None = None,
    language: str = "en",
    timeout: int = 20,
    dry_run: bool = False,
) -> dict:
    """
    Run one release with an atomic persistent execution reservation.

    Dry runs never mutate execution state. A successful Telegram delivery
    is committed as COMPLETED; every unsuccessful attempt is marked FAILED
    so the next watchdog invocation can retry it.
    """
    current_time = current_time if current_time is not None else _now()
    if resolved is None:
        resolved = resolve_edition_slot(current_time, language=language)

    edition_id = resolved["edition_id"]
    slot_time = _edition_slot_datetime(resolved)
    age_hours = (
        current_time.astimezone(TIMEZONE) - slot_time
    ).total_seconds() / 3600

    if age_hours < 0:
        return {
            "status": "SKIPPED",
            "edition_id": edition_id,
            "reason": "SLOT_NOT_ACTIVE",
        }
    if age_hours > MAX_CATCHUP_HOURS:
        return {
            "status": "SKIPPED",
            "edition_id": edition_id,
            "reason": "SLOT_TOO_OLD",
        }

    if dry_run:
        return _run_mobile_telegram_release(
            current_time=current_time,
            resolved=resolved,
            language=language,
            timeout=timeout,
            dry_run=True,
        )

    memory = EditionMemory()
    try:
        state = memory.status(edition_id)

        # The delivery log is authoritative if Telegram accepted the
        # complete edition but the process stopped before memory.complete().
        if newspaper_delivery_already_sent(edition_id):
            # Telegram delivery log is authoritative. Do not acquire a new
            # RUNNING reservation merely to reconcile an already-sent edition:
            # that reservation can block a later duplicate/catch-up slot.
            if state != COMPLETED:
                memory.complete(edition_id)
            return {
                "status": "SKIPPED",
                "edition_id": edition_id,
                "reason": "ALREADY_SENT",
            }

        if state == COMPLETED:
            return {
                "status": "FAILED",
                "edition_id": edition_id,
                "reason": "COMPLETED_BUT_DELIVERY_NOT_RECORDED",
            }

        if not memory.start(edition_id):
            # A live reservation is not a successful skip: it means this
            # due publication slot is blocked. Surface it as a failed run
            # so Actions alerts and the next scheduled poll retries it.
            return {
                "status": "FAILED",
                "edition_id": edition_id,
                "reason": "EDITION_RUNNING",
                "previous_status": state,
            }

        try:
            result = _run_mobile_telegram_release(
                current_time=current_time,
                resolved=resolved,
                language=language,
                timeout=timeout,
                dry_run=False,
            )
        except Exception:
            memory.fail(edition_id)
            raise

        if (
            result.get("status") == "SENT"
            or (
                result.get("status") == "SKIPPED"
                and result.get("reason") == "ALREADY_SENT"
            )
        ):
            memory.complete(edition_id)
        else:
            memory.fail(edition_id)

        return result
    finally:
        memory.close()


def run_mobile_telegram_watchdog(
    *,
    current_time: datetime | None = None,
    language: str = "en",
    timeout: int = 20,
    dry_run: bool = False,
) -> dict:
    """
    Process every due publication slot in chronological order.

    The watchdog never advances directly to only the latest slot.
    It checks all due slots returned by get_due_edition_slots()
    and processes them one by one.

    A failed slot stops the current watchdog run so the next
    invocation can retry it and preserve chronological catch-up.
    """

    current_time = (
        current_time
        if current_time is not None
        else _now()
    )

    due_slots = get_due_edition_slots(
        current_time,
        language=language,
    )

    results = []
    sent = 0
    skipped = 0

    seen_edition_ids: set[str] = set()

    for resolved in due_slots:
        edition_id = resolved["edition_id"]

        # Slot discovery may yield the same edition more than once when
        # multiple due windows resolve to one catch-up edition. Never reserve
        # or publish the same edition twice within one watchdog invocation.
        if edition_id in seen_edition_ids:
            continue
        seen_edition_ids.add(edition_id)

        result = run_mobile_telegram_release(
            current_time=current_time,
            resolved=resolved,
            language=language,
            timeout=timeout,
            dry_run=dry_run,
        )

        results.append(result)

        status = result.get("status")

        if status == "SENT":
            sent += 1
            continue

        if status == "SKIPPED":
            reason = result.get("reason")

            # Expired slots are intentionally not published, but must not
            # block a later due slot that is still inside the catch-up window.
            if reason == "SLOT_TOO_OLD":
                skipped += 1
                continue

            # Only a confirmed prior Telegram delivery is a benign skip.
            # A stale/live RUNNING reservation must never be reported as
            # a successful watchdog completion with zero pages delivered.
            if (
                reason == "ALREADY_SENT"
                and result.get("previous_status") != RUNNING
            ):
                skipped += 1
                continue

            return {
                "status": "FAILED",
                "processed": results,
                "sent": sent,
                "skipped": skipped,
                "failed": 1,
                "reason": (
                    "EDITION_RUNNING"
                    if result.get("previous_status") == RUNNING
                    else reason or "UNEXPECTED_SKIP"
                ),
            }

        return {
            "status": "FAILED",
            "processed": results,
            "sent": sent,
            "skipped": skipped,
            "failed": 1,
        }

    return {
        "status": "COMPLETED",
        "processed": results,
        "sent": sent,
        "skipped": skipped,
        "failed": 0,
    }


def run_forever(
    *,
    poll_seconds: int = POLL_SECONDS,
) -> None:
    """
    Persistent hosted scheduler.

    The host must provide persistent storage for the data/ directory.
    """

    print(
        "AROUND THE MAIN Mobile-only scheduler started"
    )
    print(
        "Timezone:",
        DEFAULT_TIMEZONE,
    )
    print(
        "Slots: 07:00 / 13:00 / 20:00"
    )
    print(
        "Audio: DISABLED"
    )
    print(
        "Full Edition: DISABLED"
    )

    while True:
        try:
            result = (
                run_mobile_telegram_release()
            )

            if result.get("status") not in {
                "SKIPPED",
            }:
                print(
                    "RELEASE RESULT:",
                    result,
                )

        except Exception as exc:
            print(
                "SCHEDULER ERROR:",
                repr(exc),
            )

        time.sleep(
            max(
                10,
                int(poll_seconds),
            )
        )


if __name__ == "__main__":
    run_forever()
