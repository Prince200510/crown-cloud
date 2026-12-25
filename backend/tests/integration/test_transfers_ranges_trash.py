"""Integration tests: chunk boundaries, idempotent/mismatched parts, scanner quarantine, ranges, previews, If-Match, trash/purge."""

from __future__ import annotations

import hashlib
import uuid

import pytest
from sqlalchemy import update

from app.db.engine import write_transaction
from app.db.models import BackupRun, StoreMetadata, utc_now_iso
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    create_user_via_admin,
    login_and_get_csrf,
    make_client,
    mut_headers,
    upload_bytes_e2e,
)


@pytest.mark.asyncio
async def test_transfers_boundaries_retries_scanner_and_ranges(app_env) -> None:
    app, settings = app_env
    async with await make_client(app) as admin_c:
        _, csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert csrf is not None
        folder = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(csrf), json={"parent_id": "root", "name": "Transfers"})
        ).json()["id"]

        # 1. 0-byte empty file upload + download + 416 range check
        up_zero = await upload_bytes_e2e(admin_c, csrf, parent_id=folder, name="empty.txt", payload=b"")
        assert up_zero["status"] == "completed"
        r_dl0 = await admin_c.get(f"/api/v1/files/{up_zero['node_id']}/content")
        assert r_dl0.status_code == 200 and r_dl0.content == b"" and r_dl0.headers["content-length"] == "0"
        r_rng0 = await admin_c.get(f"/api/v1/files/{up_zero['node_id']}/content", headers={"Range": "bytes=0-0"})
        assert r_rng0.status_code == 416

        # 2. Multi-chunk boundary (chunk_size + 1 byte) with idempotent part retry, mismatched retry 409, and gap 409
        cs = settings.cc_chunk_bytes  # 1 MiB in test settings
        payload = (b"0123456789ABCDEF" * ((cs // 16) + 1))[: cs + 1]
        full_sha = hashlib.sha256(payload).hexdigest()
        idem_key = str(uuid.uuid4())

        r_init1 = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": idem_key}),
            json={"parent_id": folder, "name": "boundary.bin", "declared_size": len(payload), "client_sha256": full_sha},
        )
        assert r_init1.status_code == 201
        # Repeating POST /uploads with same Idempotency-Key returns same reservation
        r_init2 = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": idem_key}),
            json={"parent_id": folder, "name": "boundary.bin", "declared_size": len(payload), "client_sha256": full_sha},
        )
        assert r_init2.status_code == 201 and r_init2.json()["id"] == r_init1.json()["id"]
        up_id = r_init1.json()["id"]

        # Pending upload is invisible in listings AND blocks duplicate name reservation (409)
        assert all(i["name"] != "boundary.bin" for i in (await admin_c.get(f"/api/v1/nodes?parent={folder}")).json()["items"])
        r_dup_pending = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
            json={"parent_id": folder, "name": "BOUNDARY.BIN", "declared_size": 10},
        )
        assert r_dup_pending.status_code == 409 and r_dup_pending.json()["code"] == "name_conflict"

        # Out-of-order gap offset rejected with 409
        p1 = payload[:cs]
        p2 = payload[cs:]
        p1_sha = hashlib.sha256(p1).hexdigest()
        p2_sha = hashlib.sha256(p2).hexdigest()
        r_gap = await admin_c.put(
            f"/api/v1/uploads/{up_id}/parts/{cs}",
            headers=mut_headers(csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": p2_sha}),
            content=p2,
        )
        assert r_gap.status_code == 409 and r_gap.json()["code"] == "offset_mismatch"

        # Upload part 0 -> succeeds
        r_p0 = await admin_c.put(
            f"/api/v1/uploads/{up_id}/parts/0",
            headers=mut_headers(csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": p1_sha}),
            content=p1,
        )
        assert r_p0.status_code == 200 and r_p0.json()["durable_offset"] == cs and r_p0.json()["duplicate_ack"] is False

        # Duplicate retry with identical bytes & hash -> idempotent 200 duplicate_ack=True
        r_p0_dup = await admin_c.put(
            f"/api/v1/uploads/{up_id}/parts/0",
            headers=mut_headers(csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": p1_sha}),
            content=p1,
        )
        assert r_p0_dup.status_code == 200 and r_p0_dup.json()["duplicate_ack"] is True

        # Duplicate retry with tampered bytes -> 409 part_mismatch
        bad_p1 = b"Z" * cs
        r_p0_bad = await admin_c.put(
            f"/api/v1/uploads/{up_id}/parts/0",
            headers=mut_headers(
                csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": hashlib.sha256(bad_p1).hexdigest()}
            ),
            content=bad_p1,
        )
        assert r_p0_bad.status_code == 409 and r_p0_bad.json()["code"] == "part_mismatch"

        # Upload final 1-byte part 1 and complete
        r_p1 = await admin_c.put(
            f"/api/v1/uploads/{up_id}/parts/{cs}",
            headers=mut_headers(csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": p2_sha}),
            content=p2,
        )
        assert r_p1.status_code == 200 and r_p1.json()["durable_offset"] == len(payload)
        assert (await admin_c.post(f"/api/v1/uploads/{up_id}/complete", headers=mut_headers(csrf))).status_code == 202
        st_done = (await admin_c.get(f"/api/v1/uploads/{up_id}")).json()
        assert st_done["status"] == "completed"
        bid = st_done["node_id"]

        # Range download (206), HEAD (200), full download SHA-256 match, multi-range (416)
        r_head = await admin_c.head(f"/api/v1/files/{bid}/content")
        assert r_head.status_code == 200 and r_head.headers["content-length"] == str(len(payload))
        assert r_head.headers["etag"] == f'"{full_sha}"'

        r_part_dl = await admin_c.get(f"/api/v1/files/{bid}/content", headers={"Range": "bytes=10-25"})
        assert r_part_dl.status_code == 206
        assert r_part_dl.content == payload[10:26]
        assert r_part_dl.headers["content-range"] == f"bytes 10-25/{len(payload)}"
        assert r_part_dl.headers["cache-control"] == "private, no-store"

        r_multi = await admin_c.get(f"/api/v1/files/{bid}/content", headers={"Range": "bytes=0-5,10-15"})
        assert r_multi.status_code == 416

        # 3. Local offline scanner fail-closed tests: infected, error, and timeout ALL quarantine & release name!
        for marker, fname, expected_code in [
            (b"EICAR-MALWARE-MARKER", "malware.bin", "malware_detected"),
            (b"SCANNER-ERROR-MARKER", "scanerr.bin", "scanner_error"),
            (b"SCANNER-TIMEOUT-MARKER", "scantimeout.bin", "scanner_timeout"),
        ]:
            res = await upload_bytes_e2e(admin_c, csrf, parent_id=folder, name=fname, payload=marker)
            assert res["status"] == "quarantined", res
            assert res["failure_code"] == expected_code
            assert res["node_id"] is None
            # Name was freed immediately (quarantined node removed)
            assert all(i["name"] != fname for i in (await admin_c.get(f"/api/v1/nodes?parent={folder}")).json()["items"])

        # 4. Safe preview headers: HTML & SVG force attachment + nosniff + sandbox CSP
        up_svg = await upload_bytes_e2e(
            admin_c, csrf, parent_id=folder, name="logo.svg", payload=b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        )
        r_prev_svg = await admin_c.get(f"/api/v1/files/{up_svg['node_id']}/preview")
        assert r_prev_svg.status_code == 200
        assert r_prev_svg.headers["content-disposition"].startswith("attachment;")
        assert r_prev_svg.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in r_prev_svg.headers["content-security-policy"]

        # 5. Over-limit file returns 413; quota exceeded returns 507
        r_big = await admin_c.post(
            "/api/v1/uploads",
            headers=mut_headers(csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
            json={"parent_id": folder, "name": "huge.bin", "declared_size": settings.cc_max_file_bytes + 1},
        )
        assert r_big.status_code == 413

        q_user, q_c, _ = await create_user_via_admin(
            admin_c,
            csrf,
            email="quoted@crown.test",
            temp_password="marble-cedar-temp-1111",
            final_password="marble-cedar-final-2222",
            capability_mask="RW",
            quota_bytes=50,
            app=app,
        )
        try:
            await admin_c.put(
                f"/api/v1/users/{q_user['id']}/grants",
                headers=mut_headers(csrf),
                json={"grants": [{"folder_id": folder, "mask": "RW", "entry_type": "personal"}]},
            )
            _, q_csrf = await login_and_get_csrf(q_c, "quoted@crown.test", "marble-cedar-final-2222")
            assert q_csrf is not None
            r_507 = await q_c.post(
                "/api/v1/uploads",
                headers=mut_headers(q_csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
                json={"parent_id": folder, "name": "overquota.bin", "declared_size": 100},
            )
            assert r_507.status_code == 507
        finally:
            await q_c.aclose()


@pytest.mark.asyncio
async def test_rename_if_match_trash_restore_collision_and_admin_purge(app_env) -> None:
    app, _settings = app_env
    async with await make_client(app) as admin_c:
        _, csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert csrf is not None
        folder = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(csrf), json={"parent_id": "root", "name": "Docs"})
        ).json()["id"]

        up1 = await upload_bytes_e2e(admin_c, csrf, parent_id=folder, name="notes.txt", payload=b"version 1")
        nid = up1["node_id"]
        detail = await admin_c.get(f"/api/v1/nodes/{nid}")
        etag = detail.headers["etag"]

        # Stale If-Match rejected with 412
        r_stale = await admin_c.patch(
            f"/api/v1/nodes/{nid}",
            headers=mut_headers(csrf, extra={"If-Match": '"rev-999"'}),
            json={"name": "notes-v2.txt"},
        )
        assert r_stale.status_code == 412

        # Matching If-Match renames & increments revision
        r_ren = await admin_c.patch(
            f"/api/v1/nodes/{nid}",
            headers=mut_headers(csrf, extra={"If-Match": etag}),
            json={"name": "notes-v2.txt"},
        )
        assert r_ren.status_code == 200 and r_ren.json()["name"] == "notes-v2.txt"

        # Trash notes-v2.txt, upload a new active notes-v2.txt -> restore collides (409) -> restore with new_name succeeds!
        assert (await admin_c.delete(f"/api/v1/nodes/{nid}", headers=mut_headers(csrf))).status_code == 204
        up2 = await upload_bytes_e2e(admin_c, csrf, parent_id=folder, name="notes-v2.txt", payload=b"version 2")
        assert up2["status"] == "completed"

        r_col = await admin_c.post(f"/api/v1/trash/{nid}/restore", headers=mut_headers(csrf))
        assert r_col.status_code == 409 and r_col.json()["code"] == "name_conflict"

        r_rest = await admin_c.post(
            f"/api/v1/trash/{nid}/restore", headers=mut_headers(csrf), json={"new_name": "notes-restored.txt"}
        )
        assert r_rest.status_code == 200 and r_rest.json()["name"] == "notes-restored.txt"

        # Re-trash and test backup pin blocking purge (409), wrong confirm_name (422), then real admin purge (202)
        assert (await admin_c.delete(f"/api/v1/nodes/{nid}", headers=mut_headers(csrf))).status_code == 204

        pin_run_id = str(uuid.uuid4())
        with write_transaction(app.state.runtime.session_factory) as db:
            db.add(
                BackupRun(
                    run_id=pin_run_id,
                    retention_tier="daily",
                    status="running",
                    snapshot_id="snap-pin-test",
                    backup_volume_guid="vol-bak",
                    started_at=utc_now_iso(),
                )
            )
            db.flush()
            db.execute(update(StoreMetadata).where(StoreMetadata.id == 1).values(purge_blocked_by_backup_run_id=pin_run_id))

        r_pinned = await admin_c.request(
            "DELETE",
            f"/api/v1/trash/{nid}",
            headers=mut_headers(csrf),
            json={"confirm_name": "notes-restored.txt"},
        )
        assert r_pinned.status_code == 409 and r_pinned.json()["code"] == "backup_in_progress"

        # Release backup pin
        with write_transaction(app.state.runtime.session_factory) as db:
            db.execute(update(StoreMetadata).where(StoreMetadata.id == 1).values(purge_blocked_by_backup_run_id=None))

        r_bad_confirm = await admin_c.request(
            "DELETE",
            f"/api/v1/trash/{nid}",
            headers=mut_headers(csrf),
            json={"confirm_name": "wrong-name.txt"},
        )
        assert r_bad_confirm.status_code == 422

        r_purge = await admin_c.request(
            "DELETE",
            f"/api/v1/trash/{nid}",
            headers=mut_headers(csrf),
            json={"confirm_name": "notes-restored.txt"},
        )
        assert r_purge.status_code == 202
        # Purged node is gone from Trash and DB
        assert all(i["id"] != nid for i in (await admin_c.get("/api/v1/trash")).json()["items"])
