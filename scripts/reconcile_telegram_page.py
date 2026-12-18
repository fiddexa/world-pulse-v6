"""Operator-confirmed reconciliation of an ambiguous Telegram newspaper page.

Inspect the target Telegram channel first. This command does not contact Telegram
and must only be used after a human has confirmed whether the page is present.
"""
from __future__ import annotations

import argparse

from pipeline.edition_delivery_log import (
    TELEGRAM_NEWSPAPER,
    SQLiteEditionDeliveryLog,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edition-id", required=True)
    parser.add_argument("--page", required=True, type=int)
    parser.add_argument(
        "--outcome",
        required=True,
        choices=("sent", "not-sent"),
        help="Operator-confirmed state after inspecting the Telegram channel",
    )
    parser.add_argument("--message-id", type=int)
    args = parser.parse_args()

    if args.message_id is not None and args.outcome != "sent":
        parser.error("--message-id is only valid with --outcome sent")

    log = SQLiteEditionDeliveryLog()
    try:
        changed = log.resolve_page_uncertain(
            {"edition_id": args.edition_id},
            TELEGRAM_NEWSPAPER,
            args.page,
            delivered=args.outcome == "sent",
            message_id=args.message_id,
        )
    finally:
        log.close()

    if not changed:
        print(
            "No UNKNOWN delivery record was changed. "
            "Check the edition ID, page number, and current status."
        )
        return 2

    print(
        f"Resolved {args.edition_id} page {args.page}: "
        f"{'SENT' if args.outcome == 'sent' else 'NOT_SENT'}"
    )
    print("The next scheduled production run can safely continue.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
