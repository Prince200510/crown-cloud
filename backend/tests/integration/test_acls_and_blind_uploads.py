"""Integration tests: nearest-ancestor ACLs, mask=0 denial + reopen, blind W-only, protected subtrees, ancestor trash."""

from __future__ import annotations

import pytest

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
async def test_nested_denial_reopen_breadcrumbs_and_protected_subtree(app_env) -> None:
    app, _settings = app_env
    async with await make_client(app) as admin_c:
        _, admin_csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert admin_csrf is not None

        # Build Root -> A -> X -> B -> C -> D
        async def mk(parent: str, name: str) -> str:
            r = await admin_c.post("/api/v1/folders", headers=mut_headers(admin_csrf), json={"parent_id": parent, "name": name})
            assert r.status_code == 201, r.text
            return r.json()["id"]

        f_a = await mk("root", "A")
        f_x = await mk(f_a, "X")
        f_b = await mk(f_x, "B")
        f_c = await mk(f_b, "C")
        f_d = await mk(f_c, "D")
        f_hidden_sibling = await mk("root", "AdminSecret")

        up_b = await upload_bytes_e2e(admin_c, admin_csrf, parent_id=f_b, name="secret-in-B.txt", payload=b"top secret")
        up_d = await upload_bytes_e2e(admin_c, admin_csrf, parent_id=f_d, name="readable-in-D.txt", payload=b"hello D")
        assert up_b["status"] == "completed" and up_d["status"] == "completed"

        # Create RW user Alice with A=RW(personal), B=NONE(override), C=R(shared)
        alice, alice_c, _ = await create_user_via_admin(
            admin_c,
            admin_csrf,
            email="alice-acl@crown.test",
            temp_password="copper-river-temp-1111",
            final_password="copper-river-final-2222",
            capability_mask="RW",
            app=app,
        )
        try:
            r_g = await admin_c.put(
                f"/api/v1/users/{alice['id']}/grants",
                headers=mut_headers(admin_csrf),
                json={
                    "grants": [
                        {"folder_id": f_a, "mask": "RW", "entry_type": "personal"},
                        {"folder_id": f_b, "mask": "NONE", "entry_type": "override"},
                        {"folder_id": f_c, "mask": "R", "entry_type": "shared"},
                    ]
                },
            )
            assert r_g.status_code == 200, r_g.text
            _, alice_csrf = await login_and_get_csrf(alice_c, "alice-acl@crown.test", "copper-river-final-2222")
            assert alice_csrf is not None

            # 1. Roots split personal (A) and shared (C)
            roots = (await alice_c.get("/api/v1/roots")).json()
            assert [r["id"] for r in roots["personal"]] == [f_a]
            assert [r["id"] for r in roots["shared"]] == [f_c]

            # 2. Listing X hides B (explicit mask=0) completely
            list_x = (await alice_c.get(f"/api/v1/nodes?parent={f_x}")).json()
            assert list_x["items"] == []

            # 3. Indistinguishable 404 for B, secret-in-B, AdminSecret, and random nonexistent UUID
            for hidden_id in (f_b, up_b["node_id"], f_hidden_sibling, "00000000-0000-4000-8000-000000000999"):
                r_h = await alice_c.get(f"/api/v1/nodes/{hidden_id}")
                assert r_h.status_code == 404 and r_h.json()["code"] == "not_found"

            # 4. Search excludes secret-in-B while finding readable-in-D
            s_secret = (await alice_c.get("/api/v1/nodes?q=secret")).json()
            assert s_secret["items"] == []
            s_d = (await alice_c.get("/api/v1/nodes?q=readable")).json()
            assert [i["id"] for i in s_d["items"]] == [up_d["node_id"]]

            # 5. Reopened D has breadcrumbs [C, D] — unauthorized B, X, A are stripped!
            d_detail = (await alice_c.get(f"/api/v1/nodes/{f_d}")).json()
            assert [b["name"] for b in d_detail["breadcrumbs"]] == ["C", "D"]
            assert d_detail["node"]["effective_mask"] == "R"

            # 6. Writing inside R-only reopened D fails 403
            r_write_d = await alice_c.post(
                "/api/v1/folders", headers=mut_headers(alice_csrf), json={"parent_id": f_d, "name": "NoWrite"}
            )
            assert r_write_d.status_code == 403

            # 7. Non-admin CANNOT rename or trash grant root A (403 grant_root_protected)
            r_ren_a = await alice_c.patch(
                f"/api/v1/nodes/{f_a}",
                headers=mut_headers(alice_csrf, extra={"If-Match": '"rev-1"'}),
                json={"name": "RenamedA"},
            )
            assert r_ren_a.status_code == 403 and r_ren_a.json()["code"] == "grant_root_protected"
            assert (await alice_c.delete(f"/api/v1/nodes/{f_a}", headers=mut_headers(alice_csrf))).status_code == 403

            # 8. Non-admin CANNOT rename or trash X because X contains protected/inaccessible descendants B & C (generic 403, no name leaks!)
            r_trash_x = await alice_c.delete(f"/api/v1/nodes/{f_x}", headers=mut_headers(alice_csrf))
            assert r_trash_x.status_code == 403 and r_trash_x.json()["code"] == "protected_subtree"
            assert "B" not in r_trash_x.json()["detail"] and "C" not in r_trash_x.json()["detail"]

            # 9. Admin trashes A -> hides directly granted C and D immediately, while preserving nested grants for admin review!
            assert (await admin_c.delete(f"/api/v1/nodes/{f_a}", headers=mut_headers(admin_csrf))).status_code == 204
            assert (await alice_c.get("/api/v1/roots")).json() == {"personal": [], "shared": []}
            assert (await alice_c.get(f"/api/v1/nodes/{f_c}")).status_code == 404
            assert (await alice_c.get(f"/api/v1/files/{up_d['node_id']}/content")).status_code == 404
            # Regular user cannot see admin-trashed ancestor A in Trash
            assert (await alice_c.get("/api/v1/trash")).json()["items"] == []

            # Admin sees A in Trash with nested_grants_count == 3 (A, B, C preserved!)
            admin_trash = (await admin_c.get("/api/v1/trash")).json()["items"]
            assert len(admin_trash) == 1 and admin_trash[0]["id"] == f_a and admin_trash[0]["nested_grants_count"] == 3

            # Admin restores A -> Alice regains C & D immediately!
            assert (await admin_c.post(f"/api/v1/trash/{f_a}/restore", headers=mut_headers(admin_csrf))).status_code == 200
            assert (await alice_c.get(f"/api/v1/nodes/{f_d}")).status_code == 200
        finally:
            await alice_c.aclose()


@pytest.mark.asyncio
async def test_blind_write_only_user_zero_leakage_and_no_collision_probes(app_env) -> None:
    app, _settings = app_env
    async with await make_client(app) as admin_c:
        _, admin_csrf = await login_and_get_csrf(admin_c, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert admin_csrf is not None

        dropbox = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(admin_csrf), json={"parent_id": "root", "name": "Dropbox"})
        ).json()["id"]
        pre_sub = (
            await admin_c.post("/api/v1/folders", headers=mut_headers(admin_csrf), json={"parent_id": dropbox, "name": "Invoices"})
        ).json()["id"]
        pre_file = await upload_bytes_e2e(admin_c, admin_csrf, parent_id=dropbox, name="report.pdf", payload=b"%PDF-1.7\nexisting")

        bob, bob_c, _ = await create_user_via_admin(
            admin_c,
            admin_csrf,
            email="bob-w@crown.test",
            temp_password="silver-canyon-temp-1111",
            final_password="silver-canyon-final-2222",
            capability_mask="W",
            app=app,
        )
        try:
            await admin_c.put(
                f"/api/v1/users/{bob['id']}/grants",
                headers=mut_headers(admin_csrf),
                json={"grants": [{"folder_id": dropbox, "mask": "W", "entry_type": "shared"}]},
            )
            _, bob_csrf = await login_and_get_csrf(bob_c, "bob-w@crown.test", "silver-canyon-final-2222")
            assert bob_csrf is not None

            # W-only user sees dropbox root with effective_mask="W"
            roots = (await bob_c.get("/api/v1/roots")).json()
            assert len(roots["shared"]) == 1 and roots["shared"][0]["effective_mask"] == "W"

            # W-only CANNOT list dropbox (403 on explicit grant root), CANNOT probe child folder/file (404!), CANNOT view recent/trash (403)
            assert (await bob_c.get(f"/api/v1/nodes?parent={dropbox}")).status_code == 403
            assert (await bob_c.get(f"/api/v1/nodes?parent={pre_sub}")).status_code == 404
            assert (await bob_c.get(f"/api/v1/nodes/{pre_sub}")).status_code == 404
            assert (await bob_c.get(f"/api/v1/files/{pre_file['node_id']}/content")).status_code == 404
            assert (await bob_c.get("/api/v1/recent")).status_code == 403
            assert (await bob_c.get("/api/v1/trash")).status_code == 403
            assert (await bob_c.get("/api/v1/admin/device")).status_code == 403

            # Storage summary hides physical capacity AND directory counts for W-only user
            st = (await bob_c.get("/api/v1/storage")).json()
            assert st["physical"] is None
            assert st["accessible_file_count"] is None
            assert st["accessible_folder_count"] is None

            # Blind folder creation onto existing "Invoices" succeeds with random suffix (NEVER 409!)
            r_bf = await bob_c.post(
                "/api/v1/folders", headers=mut_headers(bob_csrf), json={"parent_id": dropbox, "name": "Invoices"}
            )
            assert r_bf.status_code == 201, r_bf.text
            bf = r_bf.json()
            assert bf["blind_submission"] is True and bf["revision"] is None
            assert bf["name"].startswith("Invoices-") and bf["name"] != "Invoices"

            # Blind file upload onto existing "report.pdf" succeeds with random suffix before .pdf (NEVER 409!)
            up_blind = await upload_bytes_e2e(bob_c, bob_csrf, parent_id=dropbox, name="report.pdf", payload=b"blind drop bytes")
            assert up_blind["status"] == "completed" and up_blind["blind_submission"] is True
            assert up_blind["reserved_name"].startswith("report-") and up_blind["reserved_name"].endswith(".pdf")
        finally:
            await bob_c.aclose()
