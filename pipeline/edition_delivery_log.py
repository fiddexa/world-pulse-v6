"""
AROUND THE MAIN v6 - Edition Delivery Log

Persistent edition-level idempotency for channel delivery.

Event-level delivery remains handled by DeliveryLog.
This layer tracks the publication of a complete edition.
"""

import hashlib
import sqlite3
from pathlib import Path
from typing import Any


TELEGRAM = "telegram"
TELEGRAM_NEWSPAPER = "telegram_newspaper"

READY = "READY"
SENT = "SENT"
FAILED = "FAILED"


def edition_fingerprint(edition_publication: Any) -> str:
    """
    Return a deterministic fingerprint for an edition publication package.

    Edition ID is the primary identity. When no edition ID is available,
    the Telegram publication text is used as a deterministic fallback.
    """
    if not isinstance(edition_publication, dict):
        return ""

    edition_id = str(
        edition_publication.get("edition_id", "")
    ).strip()

    if edition_id:
        payload = f"edition:{edition_id}"
    else:
        telegram = edition_publication.get("telegram")

        if not isinstance(telegram, dict):
            return ""

        text = str(
            telegram.get("text", "")
        ).strip()

        if not text:
            return ""

        payload = f"telegram:{text}"

    return hashlib.sha256(
        payload.encode("utf-8")
    ).hexdigest()


class SQLiteEditionDeliveryLog:
    """
    Persistent SQLite edition-level delivery log.
    """

    def __init__(
        self,
        db_path: str | Path = "data/edition_delivery.sqlite3",
    ):
        self.db_path = Path(db_path)

        if self.db_path.parent != Path("."):
            self.db_path.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

        self._connection = sqlite3.connect(
            str(self.db_path)
        )

        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS edition_delivery_records (
                fingerprint TEXT NOT NULL,
                channel TEXT NOT NULL,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (fingerprint, channel)
            )
            """
        )

        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS edition_delivery_pages (
                fingerprint TEXT NOT NULL,
                channel TEXT NOT NULL,
                page_number INTEGER NOT NULL,
                message_id INTEGER,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (fingerprint, channel, page_number)
            )
            """
        )

        self._connection.commit()

    @staticmethod
    def _valid_channel(channel: Any) -> bool:
        return channel in {
            TELEGRAM,
            TELEGRAM_NEWSPAPER,
        }

    def has_been_sent(
        self,
        edition_publication: Any,
        channel: Any,
    ) -> bool:
        fingerprint = edition_fingerprint(
            edition_publication
        )

        if not fingerprint or not self._valid_channel(channel):
            return False

        row = self._connection.execute(
            """
            SELECT status
            FROM edition_delivery_records
            WHERE fingerprint = ?
              AND channel = ?
            """,
            (
                fingerprint,
                channel,
            ),
        ).fetchone()

        return row is not None and row[0] == SENT

    def record_sent(
        self,
        edition_publication: Any,
        channel: Any,
    ) -> bool:
        fingerprint = edition_fingerprint(
            edition_publication
        )

        if not fingerprint or not self._valid_channel(channel):
            return False

        self._connection.execute(
            """
            INSERT INTO edition_delivery_records (
                fingerprint,
                channel,
                status
            )
            VALUES (?, ?, ?)
            ON CONFLICT(fingerprint, channel)
            DO UPDATE SET
                status = excluded.status,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                fingerprint,
                channel,
                SENT,
            ),
        )

        self._connection.commit()

        return True

    def record_failed(
        self,
        edition_publication: Any,
        channel: Any,
    ) -> bool:
        fingerprint = edition_fingerprint(
            edition_publication
        )

        if not fingerprint or not self._valid_channel(channel):
            return False

        self._connection.execute(
            """
            INSERT INTO edition_delivery_records (
                fingerprint,
                channel,
                status
            )
            VALUES (?, ?, ?)
            ON CONFLICT(fingerprint, channel)
            DO UPDATE SET
                status = excluded.status,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                fingerprint,
                channel,
                FAILED,
            ),
        )

        self._connection.commit()

        return True

    def status(
        self,
        edition_publication: Any,
        channel: Any,
    ) -> str | None:
        fingerprint = edition_fingerprint(
            edition_publication
        )

        if not fingerprint or not self._valid_channel(channel):
            return None

        row = self._connection.execute(
            """
            SELECT status
            FROM edition_delivery_records
            WHERE fingerprint = ?
              AND channel = ?
            """,
            (
                fingerprint,
                channel,
            ),
        ).fetchone()

        if row is None:
            return None

        return row[0]

    def page_has_been_sent(
        self,
        edition_publication: Any,
        channel: Any,
        page_number: int,
    ) -> bool:
        fingerprint = edition_fingerprint(edition_publication)
        if (
            not fingerprint
            or not self._valid_channel(channel)
            or int(page_number) < 1
        ):
            return False

        row = self._connection.execute(
            """
            SELECT status
            FROM edition_delivery_pages
            WHERE fingerprint = ?
              AND channel = ?
              AND page_number = ?
            """,
            (fingerprint, channel, int(page_number)),
        ).fetchone()
        return row is not None and row[0] == SENT

    def page_status(self, edition_publication: Any, channel: Any, page_number: int) -> str | None:
        fingerprint = edition_fingerprint(edition_publication)
        if not fingerprint or not self._valid_channel(channel) or int(page_number) < 1:
            return None
        row = self._connection.execute(
            "SELECT status FROM edition_delivery_pages WHERE fingerprint = ? AND channel = ? AND page_number = ?",
            (fingerprint, channel, int(page_number)),
        ).fetchone()
        return row[0] if row is not None else None

    def claim_page_attempt(
        self,
        edition_publication: Any,
        channel: Any,
        page_number: int,
    ) -> bool:
        """Atomically claim a page for one sender only.

        A missing page or an operator-confirmed NOT_SENT page may be claimed.
        SENT and UNKNOWN pages are never overwritten by a new attempt.
        """
        fingerprint = edition_fingerprint(edition_publication)
        if (
            not fingerprint
            or not self._valid_channel(channel)
            or int(page_number) < 1
        ):
            return False

        cursor = self._connection.execute(
            """
            INSERT INTO edition_delivery_pages (
                fingerprint, channel, page_number, message_id, status
            )
            VALUES (?, ?, ?, NULL, 'UNKNOWN')
            ON CONFLICT(fingerprint, channel, page_number)
            DO UPDATE SET
                status = 'UNKNOWN',
                message_id = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE edition_delivery_pages.status = 'NOT_SENT'
            """,
            (fingerprint, channel, int(page_number)),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    def record_page_uncertain(self, edition_publication: Any, channel: Any, page_number: int) -> bool:
        fingerprint = edition_fingerprint(edition_publication)
        if not fingerprint or not self._valid_channel(channel) or int(page_number) < 1:
            return False
        cursor = self._connection.execute(
            """
            INSERT INTO edition_delivery_pages (
                fingerprint, channel, page_number, message_id, status
            )
            VALUES (?, ?, ?, NULL, 'UNKNOWN')
            ON CONFLICT(fingerprint, channel, page_number)
            DO UPDATE SET
                status = 'UNKNOWN',
                updated_at = CURRENT_TIMESTAMP
            WHERE edition_delivery_pages.status IN ('NOT_SENT', 'UNKNOWN')
            """,
            (fingerprint, channel, int(page_number)),
        )
        self._connection.commit()
        return cursor.rowcount == 1
    def resolve_page_uncertain(
        self,
        edition_publication: Any,
        channel: Any,
        page_number: int,
        *,
        delivered: bool,
        message_id: int | None = None,
    ) -> bool:
        """
        Resolve an UNKNOWN page only after an operator checks the channel.

        delivered=True marks the page SENT; delivered=False marks it
        NOT_SENT so the next normal release attempt may send it.
        """
        fingerprint = edition_fingerprint(edition_publication)
        if (
            not fingerprint
            or not self._valid_channel(channel)
            or int(page_number) < 1
            or not isinstance(delivered, bool)
        ):
            return False

        new_status = SENT if delivered else "NOT_SENT"
        cursor = self._connection.execute(
            """
            UPDATE edition_delivery_pages
            SET status = ?,
                message_id = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE fingerprint = ?
              AND channel = ?
              AND page_number = ?
              AND status = 'UNKNOWN'
            """,
            (
                new_status,
                message_id if delivered else None,
                fingerprint,
                channel,
                int(page_number),
            ),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    def record_page_sent(
        self,
        edition_publication: Any,
        channel: Any,
        page_number: int,
        message_id: int | None = None,
    ) -> bool:
        fingerprint = edition_fingerprint(edition_publication)
        if (
            not fingerprint
            or not self._valid_channel(channel)
            or int(page_number) < 1
        ):
            return False

        self._connection.execute(
            """
            INSERT INTO edition_delivery_pages (
                fingerprint, channel, page_number, message_id, status
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(fingerprint, channel, page_number)
            DO UPDATE SET
                message_id = excluded.message_id,
                status = excluded.status,
                updated_at = CURRENT_TIMESTAMP
            """,
            (fingerprint, channel, int(page_number), message_id, SENT),
        )
        self._connection.commit()
        return True

    def clear(self) -> None:
        self._connection.execute(
            "DELETE FROM edition_delivery_records"
        )

        self._connection.commit()

    def close(self) -> None:
        self._connection.close()
