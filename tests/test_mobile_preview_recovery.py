import json
from pathlib import Path

from pipeline import mobile_telegram_production as production
from pipeline.edition_approval import APPROVAL_APPROVED, APPROVAL_REJECTED


EDITION = {
    "edition_id": "AROUND-THE-MAIN-EN-2026-12-19-0700",
    "edition_year": 2026,
    "edition_number": 1,
    "edition_label": "Morning Edition",
    "mobile_audio": {"events": []},
}


def configure_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(
        production,
        "APPROVAL_ROOT",
        tmp_path / "previews" / "mobile-production",
    )
    mobile_root = tmp_path / "newspaper" / EDITION["edition_id"] / "mobile"
    mobile_root.mkdir(parents=True)
    page = mobile_root / "page-01.png"
    page.write_bytes(b"test-page")
    return mobile_root, [page]


def test_missing_manifest_is_created_and_approved(monkeypatch, tmp_path):
    mobile_root, pages = configure_paths(monkeypatch, tmp_path)

    status = production._ensure_mobile_preview_approved(
        EDITION, pages, mobile_root
    )

    assert status == APPROVAL_APPROVED
    manifest = json.loads(
        production._approval_manifest(EDITION["edition_id"]).read_text()
    )
    assert manifest["approval_status"] == APPROVAL_APPROVED


def test_pending_manifest_is_approved_after_interrupted_run(monkeypatch, tmp_path):
    mobile_root, pages = configure_paths(monkeypatch, tmp_path)
    production._write_pending_manifest(EDITION, pages, mobile_root)

    status = production._ensure_mobile_preview_approved(
        EDITION, pages, mobile_root
    )

    assert status == APPROVAL_APPROVED


def test_rejected_manifest_is_not_automatically_approved(monkeypatch, tmp_path):
    mobile_root, pages = configure_paths(monkeypatch, tmp_path)
    manifest_path = production._write_pending_manifest(
        EDITION, pages, mobile_root
    )
    manifest = json.loads(manifest_path.read_text())
    manifest["approval_status"] = APPROVAL_REJECTED
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    status = production._ensure_mobile_preview_approved(
        EDITION, pages, mobile_root
    )

    assert status == APPROVAL_REJECTED
