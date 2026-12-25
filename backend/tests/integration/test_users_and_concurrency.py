"""Integration tests: deleted-user retention, simultaneous last-admin race, and WAL writer contention."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select

from app.db.engine import read_session
from app.db.models import AuditEvent, Node, StorageObject, User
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
async def test_deleted_user_retains_files_and_audit_while_revoking_access(app_env) -> None:
    app, _settings = app_env
    async with await make_client(app) as admin_c:
        _, admin_csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert admin_csrf is not None

        # Create folder + user Alice (RW) + grant
        f_id = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(admin_csrf), json={"parent_id": "root", "name": "Shared"})
        ).json()["id"]
        alice, alice_c, alice_csrf = await create_user_via_admin(
            admin_c,
            admin_csrf,
            email="alice@crown.test",
            temp_password="quartz-meadow-temp-1111",
            final_password="quartz-meadow-final-2222",
            capability_mask="RW",
            app=app,
        )
        try:
            r_g = await admin_c.put(
                f"/api/v1/users/{alice['id']}/grants",
                headers=mut_headers(admin_csrf),
                json={"grants": [{"folder_id": f_id, "mask": "RW", "entry_type": "personal"}]},
            )
            assert r_g.status_code == 200
            # Grant update revokes Alice's old session -> Alice logs in fresh
            assert (await alice_c.get("/api/v1/auth/me")).status_code == 401
            _, alice_csrf = await login_and_get_csrf(alice_c, "alice@crown.test", "quartz-meadow-final-2222")
            assert alice_csrf is not None

            # Alice uploads a committed file AND leaves an in-flight upload open
            up_done = await upload_bytes_e2e(
                alice_c, alice_csrf, parent_id=f_id, name="alice-report.txt", payload=b"important work bytes"
            )
            assert up_done["status"] == "completed"
            committed_node_id = up_done["node_id"]

            r_inflight = await alice_c.post(
                "/api/v1/uploads",
                headers=mut_headers(alice_csrf, extra={"Idempotency-Key": "alice-open-upload-key-1"}),
                json={"parent_id": f_id, "name": "halfway.bin", "declared_size": 100},
            )
            assert r_inflight.status_code == 201

            # Admin deletes (soft-retires) Alice
            r_del = await admin_c.delete(f"/api/v1/users/{alice['id']}", headers=mut_headers(admin_csrf))
            assert r_del.status_code == 204

            # Alice's session and login immediately fail
            assert (await alice_c.get("/api/v1/auth/me")).status_code == 401
            r_rel, _ = await login_and_get_csrf(alice_c, "alice@crown.test", "quartz-meadow-final-2222")
            assert r_rel.status_code == 401
        finally:
            await alice_c.aclose()

        # Alice's committed file & audit history stay intact under admin control; pending upload name was freed
        r_dl = await admin_c.get(f"/api/v1/files/{committed_node_id}/content")
        assert r_dl.status_code == 200 and r_dl.content == b"important work bytes"

        with read_session(app.state.runtime.session_factory) as db:
            assert db.execute(select(Node).where(Node.id == committed_node_id)).scalar_one().state == "active"
            assert db.execute(select(func.count()).select_from(AuditEvent).where(AuditEvent.actor_id == alice["id"])).scalar_one() >= 1
            assert db.execute(select(StorageObject).where(StorageObject.state == "ready")).scalar_one() is not None

        # Admin can create a brand-new user reusing alice@crown.test with a fresh UUID
        r_new = await admin_c.post(
            "/api/v1/users",
            headers=mut_headers(admin_csrf),
            json={
                "email": "alice@crown.test",
                "temporary_password": "cedar-summit-temp-3333",
                "role": "user",
                "capability_mask": "R",
            },
        )
        assert r_new.status_code == 201 and r_new.json()["id"] != alice["id"]


@pytest.mark.asyncio
async def test_simultaneous_last_admin_disable_race(app_env) -> None:
    """Two active admins race simultaneously to disable each other -> strictly 1 succeeds, DB retains 1 active admin."""
    app, _settings = app_env
    async with await make_client(app) as c_a1:
        r_a1, a1_csrf = await login_and_get_csrf(c_a1, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert r_a1.status_code == 200 and a1_csrf is not None
        a1_id = r_a1.json()["user"]["id"]

        a2_rec, c_a2, a2_csrf = await create_user_via_admin(
            c_a1,
            a1_csrf,
            email="admin2@crown.test",
            temp_password="granite-valley-temp-1010",
            final_password="granite-valley-final-2020",
            role="admin",
            capability_mask="RW",
            app=app,
        )
        a2_id = a2_rec["id"]

        try:
            # Race Admin 1 disabling Admin 2 AND Admin 2 disabling Admin 1 simultaneously
            res1, res2 = await asyncio.gather(
                c_a1.patch(f"/api/v1/users/{a2_id}", headers=mut_headers(a1_csrf), json={"active": False}),
                c_a2.patch(f"/api/v1/users/{a1_id}", headers=mut_headers(a2_csrf), json={"active": False}),
            )
            statuses = sorted([res1.status_code, res2.status_code])
            # Winner gets 200; loser gets either 409 (DB last-admin trigger) or 401 (winner already revoked loser's session)
            assert statuses in ([200, 409], [200, 401]), f"Unexpected simultaneous last-admin statuses: {statuses}"

            # Confirm DB strictly retains 1 active admin
            with read_session(app.state.runtime.session_factory) as db:
                active_admins = int(
                    db.execute(
                        select(func.count())
                        .select_from(User)
                        .where(User.role == "admin", User.active == 1, User.deleted_at.is_(None))
                    ).scalar_one()
                )
                assert active_admins == 1

            # Surviving sole admin attempting to disable, demote, or delete themselves MUST get 409 last_active_admin
            survivor_client, survivor_csrf, survivor_id = (
                (c_a1, a1_csrf, a1_id) if res1.status_code == 200 else (c_a2, a2_csrf, a2_id)
            )
            r_self_dis = await survivor_client.patch(
                f"/api/v1/users/{survivor_id}", headers=mut_headers(survivor_csrf), json={"active": False}
            )
            assert r_self_dis.status_code == 409 and r_self_dis.json()["code"] == "last_active_admin"

            r_self_dem = await survivor_client.patch(
                f"/api/v1/users/{survivor_id}", headers=mut_headers(survivor_csrf), json={"role": "user"}
            )
            assert r_self_dem.status_code == 409 and r_self_dem.json()["code"] == "last_active_admin"

            r_self_del = await survivor_client.delete(
                f"/api/v1/users/{survivor_id}", headers=mut_headers(survivor_csrf)
            )
            assert r_self_del.status_code == 409 and r_self_del.json()["code"] == "last_active_admin"
        finally:
            await c_a2.aclose()


@pytest.mark.asyncio
async def test_concurrent_sqlite_writer_contention_under_wal(app_env) -> None:
    """12 concurrent folder creations under WAL must all succeed cleanly without uncaught lock errors."""
    app, _settings = app_env
    async with await make_client(app) as admin_c:
        _, csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert csrf is not None
        root_folder = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(csrf), json={"parent_id": "root", "name": "Stress"})
        ).json()["id"]

        async def create_one(i: int) -> int:
            r = await admin_c.post(
                "/api/v1/folders",
                headers=mut_headers(csrf),
                json={"parent_id": root_folder, "name": f"Folder-{i:02d}"},
            )
            return r.status_code

        statuses = await asyncio.gather(*(create_one(i) for i in range(12)))
        assert all(s == 201 for s in statuses), f"Unexpected statuses under writer contention: {statuses}"

        # Also test concurrent duplicate name race -> strictly 1 gets 201, others get 409!
        dup_statuses = await asyncio.gather(
            *(
                admin_c.post(
                    "/api/v1/folders",
                    headers=mut_headers(csrf),
                    json={"parent_id": root_folder, "name": "SameNameRace"},
                )
                for _ in range(5)
            )
        )
        codes = sorted(r.status_code for r in dup_statuses)
        assert codes == [201, 409, 409, 409, 409], f"Expected 1x201 and 4x409, got {codes}"
