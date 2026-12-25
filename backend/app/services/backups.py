"""Verified online SQLite + immutable object backups with purge pinning and restore-drill verification."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import KeyRing, Settings
from app.db.engine import write_transaction
from app.db.models import BackupRun, Job, StoreMetadata, utc_now_iso
from app.services.audit import record_audit_event
from app.storage.integrity import stream_file_sha256_and_size
from app.storage.volume import derive_object_path, get_windows_volume_info


def run_verified_backup(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    retention_tier: str = "daily",
    backup_root: Path | None = None,
    allow_same_volume_for_test: bool = False,
    logger: logging.Logger | None = None,
) -> BackupRun:
    """Execute Section 8 backup: block purges, SQLite online backup, manifest pin, copy, verify, release."""
    target_root = backup_root or settings.cc_backup_root
    if target_root is None:
        raise ValueError("Backup destination is not configured (CC_BACKUP_ROOT).")

    src_guid, _ = get_windows_volume_info(settings.cc_storage_root)
    dst_guid, _ = get_windows_volume_info(target_root)
    if (
        not allow_same_volume_for_test
        and settings.cc_env == "production"
        and src_guid
        and dst_guid
        and src_guid.lower() == dst_guid.lower()
    ):
        raise RuntimeError("Backup destination must reside on a physically separate disk/volume.")

    run_id = str(uuid.uuid4())
    job_run_id = str(uuid.uuid4())
    snapshot_id = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{run_id[:8]}"
    started = utc_now_iso()
    snap_dir = target_root / retention_tier / snapshot_id
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_db_path = snap_dir / "crowncloud.db"
    snap_objects_dir = snap_dir / "objects"
    snap_objects_dir.mkdir(parents=True, exist_ok=True)

    keyring_versions: list[int] = []
    if settings.cc_key_file.is_file():
        keyring_versions = KeyRing.load(settings.cc_key_file).versions

    # 1. Record backup_runs & pin purges via store_metadata.purge_blocked_by_backup_run_id
    with write_transaction(session_factory) as db:
        meta = db.execute(select(StoreMetadata).where(StoreMetadata.id == 1)).scalar_one()
        if meta.purge_blocked_by_backup_run_id is not None:
            raise RuntimeError("Another backup run is already pinning purges.")
        db.add(
            Job(
                run_id=job_run_id,
                kind="backup_run",
                target_id=run_id,
                status="running",
                started_at=started,
                heartbeat_at=started,
                created_at=started,
                updated_at=started,
            )
        )
        db.flush()
        run_row = BackupRun(
            run_id=run_id,
            job_run_id=job_run_id,
            retention_tier=retention_tier,
            status="running",
            snapshot_id=snapshot_id,
            backup_volume_guid=dst_guid or settings.cc_backup_volume_guid or "local-test-volume",
            key_versions_json=json.dumps(keyring_versions),
            started_at=started,
        )
        db.add(run_row)
        db.flush()
        meta.purge_blocked_by_backup_run_id = run_id
        db.add(meta)

    try:
        # 2. Online SQLite backup (allows concurrent reads/new uploads after snapshot)
        src_conn = sqlite3.connect(str(settings.db_path))
        dst_conn = sqlite3.connect(str(snap_db_path))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # 3. Derive committed-object manifest strictly from the snapshot DB (includes trashed files, excludes staging)
        snap_conn = sqlite3.connect(str(snap_db_path))
        try:
            snap_conn.execute("PRAGMA foreign_keys = ON;")
            integrity = snap_conn.execute("PRAGMA integrity_check;").fetchone()[0]
            fk_errors = snap_conn.execute("PRAGMA foreign_key_check;").fetchall()
            sqlite_integrity_ok = 1 if str(integrity).lower() == "ok" else 0
            sqlite_fk_ok = 1 if len(fk_errors) == 0 else 0
            manifest_rows = snap_conn.execute(
                "SELECT id, byte_count, sha256 FROM objects WHERE state = 'ready' ORDER BY id ASC"
            ).fetchall()
        finally:
            snap_conn.close()

        # 4. Copy immutable objects and verify every single count, size, and SHA-256 on backup target
        manifest_entries: list[dict[str, object]] = []
        total_bytes = 0
        all_verified = True
        for oid, expected_bytes, expected_sha in manifest_rows:
            src_obj = derive_object_path(settings.objects_dir, oid)
            dst_obj = derive_object_path(snap_objects_dir, oid)
            if not src_obj.is_file():
                all_verified = False
                break
            dst_obj.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_obj, dst_obj)
            actual_sha, actual_bytes = stream_file_sha256_and_size(dst_obj)
            if actual_sha != expected_sha or actual_bytes != expected_bytes:
                all_verified = False
                break
            total_bytes += actual_bytes
            manifest_entries.append({"id": oid, "byte_count": actual_bytes, "sha256": actual_sha})

        manifest_doc = {
            "snapshot_id": snapshot_id,
            "retention_tier": retention_tier,
            "created_at": utc_now_iso(),
            "key_versions": keyring_versions,
            "object_count": len(manifest_entries),
            "total_bytes": total_bytes,
            "objects": manifest_entries,
        }
        (snap_dir / "manifest.json").write_text(json.dumps(manifest_doc, indent=2), encoding="utf-8")

        manifest_verified = 1 if (all_verified and len(manifest_entries) == len(manifest_rows)) else 0
        passed = sqlite_integrity_ok == 1 and sqlite_fk_ok == 1 and manifest_verified == 1
        done = utc_now_iso()

        with write_transaction(session_factory) as db:
            db.execute(
                update(StoreMetadata).where(StoreMetadata.id == 1).values(purge_blocked_by_backup_run_id=None)
            )
            db.execute(
                update(BackupRun)
                .where(BackupRun.run_id == run_id)
                .values(
                    status="verified" if passed else "failed",
                    object_count=len(manifest_entries),
                    total_bytes=total_bytes,
                    sqlite_integrity_ok=sqlite_integrity_ok,
                    sqlite_fk_ok=sqlite_fk_ok,
                    manifest_verified=manifest_verified,
                    completed_at=done if passed else None,
                    error_code=None if passed else "backup_verification_failed",
                )
            )
            db.execute(
                update(Job)
                .where(Job.run_id == job_run_id)
                .values(
                    status="succeeded" if passed else "failed",
                    finished_at=done,
                    last_success_at=done if passed else None,
                    updated_at=done,
                    error_code=None if passed else "backup_verification_failed",
                )
            )
            record_audit_event(
                db,
                action="backup.complete" if passed else "backup.failed",
                result="success" if passed else "failure",
                target_type="backup",
                target_id=run_id,
                bytes_count=total_bytes,
                context={
                    "snapshot_id": snapshot_id,
                    "object_count": len(manifest_entries),
                    "sqlite_integrity_ok": bool(sqlite_integrity_ok),
                    "sqlite_fk_ok": bool(sqlite_fk_ok),
                    "manifest_verified": bool(manifest_verified),
                },
                logger=logger,
            )
            result_row = db.execute(select(BackupRun).where(BackupRun.run_id == run_id)).scalar_one()
        return result_row
    except Exception as exc:
        err_now = utc_now_iso()
        with write_transaction(session_factory) as db:
            db.execute(
                update(StoreMetadata).where(StoreMetadata.id == 1).values(purge_blocked_by_backup_run_id=None)
            )
            db.execute(
                update(BackupRun)
                .where(BackupRun.run_id == run_id)
                .values(status="failed", error_code="backup_exception", error_detail=type(exc).__name__)
            )
            db.execute(
                update(Job)
                .where(Job.run_id == job_run_id)
                .values(status="failed", finished_at=err_now, updated_at=err_now, error_code="backup_exception")
            )
        raise
