"""Recovery tests: crash reconciliation, tail truncation, quarantine, missing volume 503, and backup/restore drill."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

from app.db.engine import read_session, write_transaction
from app.db.models import (
    Node,
    Operation,
    StorageObject,
    Upload,
    format_utc_iso,
    utc_now_iso,
)
from app.main import create_app
from app.services.backups import run_verified_backup
from app.storage.integrity import stream_file_sha256_and_size
from app.storage.reconciliation import reconcile_on_startup
from app.storage.transfers import quarantine_file_path, staging_part_path
from app.storage.volume import derive_object_path, write_sentinel_files
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    login_and_get_csrf,
    make_client,
    make_test_settings,
    mut_headers,
    upload_bytes_e2e,
)


@pytest.mark.asyncio
async def test_startup_reconciliation_tails_short_files_expired_and_interrupted_publishes(app_env) -> None:
    app, settings = app_env
    sf = app.state.runtime.session_factory

    async with await make_client(app) as admin_c:
        _, csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert csrf is not None
        folder = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(csrf), json={"parent_id": "root", "name": "Recovery"})
        ).json()["id"]

        # Case A: Upload with uncommitted tail bytes beyond durable_offset -> truncated on reconcile
        r_tail = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
            json={"parent_id": folder, "name": "tail.bin", "declared_size": 100},
        )
        assert r_tail.status_code == 201
        tail_up_id = r_tail.json()["id"]
        part_data = b"A" * 20
        assert (
            await admin_c.put(
                f"/api/v1/uploads/{tail_up_id}/parts/0",
                headers=mut_headers(
                    csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": hashlib.sha256(part_data).hexdigest()}
                ),
                content=part_data,
            )
        ).status_code == 200

        # Case B: Upload whose .part file was truncated shorter than durable_offset -> quarantined
        r_short = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
            json={"parent_id": folder, "name": "short.bin", "declared_size": 100},
        )
        short_up_id = r_short.json()["id"]
        assert (
            await admin_c.put(
                f"/api/v1/uploads/{short_up_id}/parts/0",
                headers=mut_headers(
                    csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": hashlib.sha256(part_data).hexdigest()}
                ),
                content=part_data,
            )
        ).status_code == 200

        # Case C: Expired upload reservation -> cleaned up & name freed
        r_exp = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
            json={"parent_id": folder, "name": "expired.bin", "declared_size": 50},
        )
        exp_up_id = r_exp.json()["id"]

        # Case D: Crash mid-publish (object already moved to objects/, DB still pending + operation executing)
        r_pub = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
            json={"parent_id": folder, "name": "crashpub.txt", "declared_size": 12},
        )
        pub_up_id = r_pub.json()["id"]
        pub_bytes = b"crash-commit"
        pub_sha = hashlib.sha256(pub_bytes).hexdigest()
        assert (
            await admin_c.put(
                f"/api/v1/uploads/{pub_up_id}/parts/0",
                headers=mut_headers(
                    csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": pub_sha}
                ),
                content=pub_bytes,
            )
        ).status_code == 200

    # Inject crash artifacts on disk & DB
    unexplained = settings.objects_dir / "unexplained-keep-me.dat"
    unexplained.write_bytes(b"never-delete-unexplained")

    with write_transaction(sf) as db:
        u_tail = db.execute(select(Upload).where(Upload.id == tail_up_id)).scalar_one()
        with open(staging_part_path(settings, u_tail.object_id), "ab") as fh:
            fh.write(b"UNCOMMITTED_TAIL_GARBAGE")

        u_short = db.execute(select(Upload).where(Upload.id == short_up_id)).scalar_one()
        u_short_oid = u_short.object_id
        with open(staging_part_path(settings, u_short_oid), "r+b") as fh:
            fh.truncate(5)

        created_past = format_utc_iso(datetime.now(UTC) - timedelta(hours=3))
        past_iso = format_utc_iso(datetime.now(UTC) - timedelta(hours=2))
        db.execute(update(Upload).where(Upload.id == exp_up_id).values(created_at=created_past, expires_at=past_iso))

        u_pub = db.execute(select(Upload).where(Upload.id == pub_up_id)).scalar_one()
        pub_obj_path = derive_object_path(settings.objects_dir, u_pub.object_id)
        pub_obj_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staging_part_path(settings, u_pub.object_id)), str(pub_obj_path))
        u_pub.status = "publishing"
        db.add(u_pub)
        db.add(
            Operation(
                id=str(uuid.uuid4()),
                kind="publish_upload",
                target_id=pub_up_id,
                phase="executing",
                expected_sha256=pub_sha,
                expected_bytes=len(pub_bytes),
                payload_json=json.dumps(
                    {"object_id": u_pub.object_id, "node_id": u_pub.node_id, "detected_mime": "text/plain"}
                ),
                created_at=utc_now_iso(),
                updated_at=utc_now_iso(),
            )
        )

    # Run startup reconciliation twice to prove idempotency
    s1 = reconcile_on_startup(sf, settings)
    assert s1.truncated_tails == 1
    assert s1.quarantined_short_files == 1
    assert s1.expired_uploads == 1
    assert s1.completed_publishes == 1
    s2 = reconcile_on_startup(sf, settings)
    assert s2.truncated_tails == 0 and s2.completed_publishes == 0

    # Verify disk and DB outcomes
    assert unexplained.is_file()  # Never deletes unexplained files
    assert quarantine_file_path(settings, u_short_oid).is_file()

    with read_session(sf) as db:
        u_tail_after = db.execute(select(Upload).where(Upload.id == tail_up_id)).scalar_one()
        assert staging_part_path(settings, u_tail_after.object_id).stat().st_size == 20

        u_short_after = db.execute(select(Upload).where(Upload.id == short_up_id)).scalar_one()
        assert u_short_after.status == "quarantined" and u_short_after.node_id is None

        u_exp_after = db.execute(select(Upload).where(Upload.id == exp_up_id)).scalar_one()
        assert u_exp_after.status == "expired" and u_exp_after.node_id is None

        u_pub_after = db.execute(select(Upload).where(Upload.id == pub_up_id)).scalar_one()
        assert u_pub_after.status == "completed"
        pub_node = db.execute(select(Node).where(Node.id == u_pub_after.node_id)).scalar_one()
        assert pub_node.state == "active"


@pytest.mark.asyncio
async def test_missing_objects_volume_returns_503_without_deleting_metadata(app_env) -> None:
    app, settings = app_env
    async with await make_client(app) as admin_c:
        _, csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert csrf is not None
        folder = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(csrf), json={"parent_id": "root", "name": "VolTest"})
        ).json()["id"]
        up = await upload_bytes_e2e(admin_c, csrf, parent_id=folder, name="keep.txt", payload=b"durable payload")
        assert up["status"] == "completed"
        node_id = up["node_id"]

        # Simulate objects volume going offline by temporarily hiding objects/
        hidden_objects = settings.cc_storage_root / "objects_offline_sim"
        settings.objects_dir.rename(hidden_objects)
        try:
            # Authenticated status & admin device stay up; heartbeat & file content fail closed with 503 storage_unavailable!
            assert (await admin_c.get("/api/v1/auth/me")).status_code == 200
            assert (await admin_c.get("/api/v1/admin/device")).status_code == 200

            r_hb = await admin_c.get("/api/v1/heartbeat")
            assert r_hb.status_code == 503 and r_hb.json()["code"] == "storage_unavailable"

            r_dl = await admin_c.get(f"/api/v1/files/{node_id}/content")
            assert r_dl.status_code == 503 and r_dl.json()["code"] == "storage_unavailable"

            # Running reconciliation while objects volume is offline MUST NOT mark objects missing or delete metadata!
            reconcile_on_startup(app.state.runtime.session_factory, settings)
            with read_session(app.state.runtime.session_factory) as db:
                node = db.execute(select(Node).where(Node.id == node_id)).scalar_one()
                obj = db.execute(select(StorageObject).where(StorageObject.id == node.object_id)).scalar_one()
                assert node.state == "active" and obj.state == "ready"
        finally:
            hidden_objects.rename(settings.objects_dir)

        # Once volume returns, file downloads cleanly again
        r_dl_ok = await admin_c.get(f"/api/v1/files/{node_id}/content")
        assert r_dl_ok.status_code == 200 and r_dl_ok.content == b"durable payload"


@pytest.mark.asyncio
async def test_verified_backup_and_clean_isolated_restore_drill(app_env, tmp_path: Path) -> None:
    app, settings = app_env
    payload = b"Verified backup and isolated restore drill bytes!\n" * 200
    expected_sha = hashlib.sha256(payload).hexdigest()

    async with await make_client(app) as admin_c:
        _, csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert csrf is not None
        folder = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(csrf), json={"parent_id": "root", "name": "BackupData"})
        ).json()["id"]
        up = await upload_bytes_e2e(admin_c, csrf, parent_id=folder, name="ledger.txt", payload=payload)
        assert up["status"] == "completed"
        file_node_id = up["node_id"]

    # 1. Run verified online backup
    bak = run_verified_backup(
        app.state.runtime.session_factory,
        settings,
        retention_tier="daily",
        allow_same_volume_for_test=True,
    )
    assert bak.status == "verified"
    assert bak.sqlite_integrity_ok == 1 and bak.sqlite_fk_ok == 1 and bak.manifest_verified == 1
    assert bak.object_count == 1 and bak.total_bytes == len(payload)

    snap_dir = settings.cc_backup_root / "daily" / bak.snapshot_id  # type: ignore[operator]
    manifest = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["object_count"] == 1
    assert manifest["objects"][0]["sha256"] == expected_sha

    # 2. Restore Drill into a brand-new isolated directory (Section 8 restore steps)
    restore_root = tmp_path / "restored_env"
    restored_settings = make_test_settings(
        restore_root,
        CC_STORAGE_ROOT=str(restore_root / "store"),
        CC_KEY_FILE=str(restore_root / "config" / "keyring.json"),
        CC_LOG_DIR=str(restore_root / "logs"),
    )
    for d in (
        restored_settings.state_dir,
        restored_settings.staging_dir,
        restored_settings.quarantine_dir,
        restored_settings.objects_dir,
        restored_settings.cc_log_dir,
        restored_settings.cc_key_file.parent,
    ):
        d.mkdir(parents=True, exist_ok=True)

    # Recover key ring, DB snapshot, and manifest-verified objects
    shutil.copy2(settings.cc_key_file, restored_settings.cc_key_file)
    shutil.copy2(snap_dir / "crowncloud.db", restored_settings.db_path)
    for entry in manifest["objects"]:
        oid = entry["id"]
        src_o = derive_object_path(snap_dir / "objects", oid)
        dst_o = derive_object_path(restored_settings.objects_dir, oid)
        dst_o.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_o, dst_o)
        sha, sz = stream_file_sha256_and_size(dst_o)
        assert sha == entry["sha256"] and sz == entry["byte_count"]

    # Ensure restored DB is in WAL mode, write matching sentinels, and revoke all sessions & challenges per Section 8
    r_conn = sqlite3.connect(str(restored_settings.db_path))
    try:
        r_conn.execute("PRAGMA journal_mode = WAL;")
        r_conn.execute("PRAGMA foreign_keys = ON;")
        assert r_conn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
        assert r_conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        store_uuid, vol_guid = r_conn.execute("SELECT store_uuid, volume_guid FROM store_metadata WHERE id = 1").fetchone()
        now = utc_now_iso()
        r_conn.execute("UPDATE sessions SET revoked_at = ?, revoked_reason = 'restore_drill' WHERE revoked_at IS NULL", (now,))
        r_conn.execute("UPDATE challenges SET revoked_at = ? WHERE consumed_at IS NULL AND revoked_at IS NULL", (now,))
        r_conn.commit()
    finally:
        r_conn.close()
    write_sentinel_files(restored_settings, store_uuid=store_uuid, volume_guid=vol_guid)

    # Boot fresh FastAPI app against the isolated restored store and verify login + SHA-256 download!
    restored_app = create_app(restored_settings)
    async with restored_app.router.lifespan_context(restored_app):
        async with await make_client(restored_app) as c_restored:
            r_l, _ = await login_and_get_csrf(c_restored, ADMIN_EMAIL, ADMIN_PASSWORD)
            assert r_l.status_code == 200
            r_dl = await c_restored.get(f"/api/v1/files/{file_node_id}/content")
            assert r_dl.status_code == 200
            assert hashlib.sha256(r_dl.content).hexdigest() == expected_sha
