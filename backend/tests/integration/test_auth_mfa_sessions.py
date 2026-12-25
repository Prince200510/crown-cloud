"""Integration tests: login, Origin/CSRF, TOTP replay, recovery-code reuse, challenge order, expiry, revocation, log redaction."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pyotp
import pytest
from sqlalchemy import update

from app.cli import cmd_bootstrap_admin, cmd_init_store
from app.db.engine import write_transaction
from app.db.models import SessionRecord, format_utc_iso
from app.main import create_app
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    TEST_ORIGIN,
    create_user_via_admin,
    login_and_get_csrf,
    make_client,
    make_test_settings,
    mut_headers,
)


@pytest.mark.asyncio
async def test_login_guards_origin_csrf_logout_and_log_redaction(app_env) -> None:
    app, settings = app_env
    async with await make_client(app) as client:
        # Public docs/schema disabled
        assert (await client.get("/docs")).status_code == 404
        assert (await client.get("/redoc")).status_code == 404
        assert (await client.get("/openapi.json")).status_code == 404

        # Non-JSON login rejected
        r_form = await client.post(
            "/api/v1/auth/login",
            headers={"Origin": TEST_ORIGIN, "Content-Type": "application/x-www-form-urlencoded"},
            content=f"email={ADMIN_EMAIL}&password={ADMIN_PASSWORD}",
        )
        assert r_form.status_code == 415

        # Missing or wrong Origin rejected with 403
        r_bad_origin = await client.post(
            "/api/v1/auth/login",
            headers={"Origin": "https://evil.example.net"},
            json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        )
        assert r_bad_origin.status_code == 403
        assert r_bad_origin.json()["code"] == "origin_forbidden"

        # Unknown account and wrong password return identical generic 401 code & detail
        r_unknown, _ = await login_and_get_csrf(client, "nobody@crown.test", "wrong-passphrase-1111")
        r_wrong, _ = await login_and_get_csrf(client, ADMIN_EMAIL, "wrong-passphrase-1111")
        assert r_unknown.status_code == 401 and r_wrong.status_code == 401
        assert r_unknown.json()["code"] == r_wrong.json()["code"] == "invalid_credentials"
        assert r_unknown.json()["detail"] == r_wrong.json()["detail"]

        # Valid login -> cookie flags + no-store + CSRF hydration
        r_ok, csrf = await login_and_get_csrf(client, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert r_ok.status_code == 200 and csrf is not None
        assert r_ok.headers["cache-control"] == "private, no-store"
        set_cookie = r_ok.headers["set-cookie"]
        assert "__Host-cc=" in set_cookie and "HttpOnly" in set_cookie and "Secure" in set_cookie and "Domain=" not in set_cookie

        r_csrf = await client.get("/api/v1/auth/csrf")
        assert r_csrf.status_code == 200 and r_csrf.json()["csrf_token"] == csrf

        # Mutation without CSRF or with wrong CSRF fails with 403
        r_no_csrf = await client.post("/api/v1/folders", headers={"Origin": TEST_ORIGIN}, json={"parent_id": "root", "name": "NoCsrf"})
        assert r_no_csrf.status_code == 403 and r_no_csrf.json()["code"] == "csrf_failed"

        r_bad_csrf = await client.post(
            "/api/v1/folders",
            headers=mut_headers("0" * 64),
            json={"parent_id": "root", "name": "BadCsrf"},
        )
        assert r_bad_csrf.status_code == 403 and r_bad_csrf.json()["code"] == "csrf_failed"

        # Logout revokes session immediately
        r_out = await client.post("/api/v1/auth/logout", headers=mut_headers(csrf))
        assert r_out.status_code == 204
        assert (await client.get("/api/v1/auth/me")).status_code == 401

        # Verify rotating log file redacted all secrets and raw Windows paths
        log_file = settings.cc_log_dir / "crowncloud.jsonl"
        log_text = log_file.read_text(encoding="utf-8")
        assert ADMIN_PASSWORD not in log_text
        assert csrf not in log_text
        assert str(settings.cc_storage_root) not in log_text


@pytest.mark.asyncio
async def test_totp_replay_recovery_reuse_and_mfa_before_password_change(app_env) -> None:
    app, _settings = app_env
    async with await make_client(app) as admin_client:
        r_login, admin_csrf = await login_and_get_csrf(admin_client, ADMIN_EMAIL, ADMIN_PASSWORD)
        assert r_login.status_code == 200 and admin_csrf is not None

        user_pw = "cobalt-meadow-prism-8821"
        user_rec, user_client, user_csrf = await create_user_via_admin(
            admin_client,
            admin_csrf,
            email="mfauser@crown.test",
            temp_password="initial-temp-passphrase-9910",
            final_password=user_pw,
            capability_mask="RW",
            app=app,
        )
        try:
            # Enroll & confirm TOTP (fresh auth right after password change)
            r_enroll = await user_client.post("/api/v1/auth/totp/enroll", headers=mut_headers(user_csrf))
            assert r_enroll.status_code == 201, r_enroll.text
            enroll_data = r_enroll.json()
            assert enroll_data["otpauth_uri"].startswith("otpauth://totp/")
            secret_b32 = enroll_data["secret_base32"]
            totp = pyotp.TOTP(secret_b32, digits=6, interval=30)
            code_now = totp.now()

            r_conf = await user_client.post(
                "/api/v1/auth/totp/confirm",
                headers=mut_headers(user_csrf),
                json={"factor_id": enroll_data["factor_id"], "code": code_now},
            )
            assert r_conf.status_code == 200, r_conf.text
            recovery_codes = r_conf.json()["recovery_codes"]
            assert len(recovery_codes) == 10

            # Admin resets user password -> user has BOTH active TOTP AND must_change=1
            reset_pw = "reset-temp-passphrase-5512"
            r_reset = await admin_client.post(
                f"/api/v1/users/{user_rec['id']}/reset-password",
                headers=mut_headers(admin_csrf),
                json={"temporary_password": reset_pw},
            )
            assert r_reset.status_code == 204
            # Existing user session immediately revoked
            assert (await user_client.get("/api/v1/auth/me")).status_code == 401
        finally:
            await user_client.aclose()

        # Login with reset password -> MUST demand TOTP first (cannot skip directly to change-password!)
        async with await make_client(app) as c_mfa:
            r_l1, ch_csrf = await login_and_get_csrf(c_mfa, "mfauser@crown.test", reset_pw)
            assert r_l1.status_code == 200
            assert r_l1.json()["status"] == "challenge_required"
            assert r_l1.json()["next_step"] == "totp_verify"
            assert ch_csrf is not None

            # Attempting to call /auth/me with challenge cookie fails 401
            assert (await c_mfa.get("/api/v1/auth/me")).status_code == 401

            # Attempting to skip TOTP and call /auth/change-password fails 401
            r_skip = await c_mfa.post(
                "/api/v1/auth/change-password",
                headers=mut_headers(ch_csrf),
                json={"new_password": "bypass-attempt-passphrase-9911"},
            )
            assert r_skip.status_code == 401

            # Replaying the exact same TOTP code used at confirm step MUST be rejected (401)!
            r_replay = await c_mfa.post(
                "/api/v1/auth/verify",
                headers=mut_headers(ch_csrf),
                json={"code": code_now},
            )
            assert r_replay.status_code == 401 and r_replay.json()["code"] == "invalid_mfa_code"

            # Use a recovery code -> advances challenge to password_change!
            used_rc = recovery_codes[0]
            r_rc = await c_mfa.post(
                "/api/v1/auth/verify",
                headers=mut_headers(ch_csrf),
                json={"code": used_rc},
            )
            assert r_rc.status_code == 200, r_rc.text
            assert r_rc.json()["status"] == "challenge_required"
            assert r_rc.json()["next_step"] == "password_change"
            pw_ch_csrf = r_rc.json()["csrf_token"]

            # Complete mandatory password change
            new_pw = "amber-lantern-summit-3390"
            r_done = await c_mfa.post(
                "/api/v1/auth/change-password",
                headers=mut_headers(pw_ch_csrf),
                json={"new_password": new_pw},
            )
            assert r_done.status_code == 200 and r_done.json()["status"] == "authenticated"

        # Now attempt to REUSE the consumed recovery code on a fresh login -> MUST be rejected!
        async with await make_client(app) as c_reuse:
            r_l2, ch2_csrf = await login_and_get_csrf(c_reuse, "mfauser@crown.test", new_pw)
            assert r_l2.status_code == 200 and r_l2.json()["next_step"] == "totp_verify" and ch2_csrf is not None
            r_reuse = await c_reuse.post(
                "/api/v1/auth/verify",
                headers=mut_headers(ch2_csrf),
                json={"code": used_rc},
            )
            assert r_reuse.status_code == 401

            # Concurrent reuse race on recovery_codes[1] -> strictly 1 succeeds, 1 fails!
            rc_race = recovery_codes[1]
            async with await make_client(app) as c_race2:
                r_l3, ch3_csrf = await login_and_get_csrf(c_race2, "mfauser@crown.test", new_pw)
                assert r_l3.status_code == 200 and ch3_csrf is not None
                res_a, res_b = await asyncio.gather(
                    c_reuse.post("/api/v1/auth/verify", headers=mut_headers(ch2_csrf), json={"code": rc_race}),
                    c_race2.post("/api/v1/auth/verify", headers=mut_headers(ch3_csrf), json={"code": rc_race}),
                )
                codes_returned = sorted([res_a.status_code, res_b.status_code])
                assert codes_returned == [200, 401], f"Expected strictly one 200 and one 401, got {codes_returned}"


@pytest.mark.asyncio
async def test_idle_expiry_heartbeat_does_not_extend_and_reauth_window(tmp_path: Path) -> None:
    settings = make_test_settings(
        tmp_path,
        CC_SESSION_IDLE_SECONDS=2,
        CC_SESSION_MAX_SECONDS=10,
        CC_REAUTH_WINDOW_SECONDS=1,
    )
    assert cmd_init_store(settings) == 0
    with patch("getpass.getpass", side_effect=[ADMIN_PASSWORD, ADMIN_PASSWORD]):
        assert cmd_bootstrap_admin(settings, email_arg=ADMIN_EMAIL) == 0

    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with await make_client(app) as client:
            r_login, csrf = await login_and_get_csrf(client, ADMIN_EMAIL, ADMIN_PASSWORD)
            assert r_login.status_code == 200 and csrf is not None
            initial_idle = r_login.json()["session"]["idle_expires_at"]
            sess_id = r_login.json()["session"]["id"]

            # Heartbeat MUST NOT extend idle_expires_at
            await asyncio.sleep(0.3)
            r_hb = await client.get("/api/v1/heartbeat")
            assert r_hb.status_code == 200
            assert r_hb.json()["idle_expires_at"] == initial_idle

            # Wait past 1s reauth window -> fresh-auth mutation fails with 403 reauth_required
            await asyncio.sleep(1.0)
            r_stale_reauth = await client.post("/api/v1/auth/totp/enroll", headers=mut_headers(csrf))
            assert r_stale_reauth.status_code == 403 and r_stale_reauth.json()["code"] == "reauth_required"

            # Re-authenticate -> rotates session & refreshes reauth window
            r_reauth = await client.post(
                "/api/v1/auth/reauth",
                headers=mut_headers(csrf),
                json={"password": ADMIN_PASSWORD},
            )
            assert r_reauth.status_code == 200
            new_csrf = r_reauth.json()["csrf_token"]
            new_sess_id = r_reauth.json()["session"]["id"]
            assert new_sess_id != sess_id

            # Fresh-auth mutation now succeeds
            r_ok_enroll = await client.post("/api/v1/auth/totp/enroll", headers=mut_headers(new_csrf))
            assert r_ok_enroll.status_code == 201

            # Wait past 2s idle timeout while polling /heartbeat -> expires strictly without extension
            await asyncio.sleep(1.1)
            assert (await client.get("/api/v1/heartbeat")).status_code == 200
            await asyncio.sleep(1.2)
            assert (await client.get("/api/v1/heartbeat")).status_code == 401
            assert (await client.get("/api/v1/auth/me")).status_code == 401

        # Verify absolute expiry is enforced even if session stays active
        async with await make_client(app) as c_abs:
            r_l, _ = await login_and_get_csrf(c_abs, ADMIN_EMAIL, ADMIN_PASSWORD)
            assert r_l.status_code == 200
            sid = r_l.json()["session"]["id"]
            earlier = format_utc_iso(datetime.now(UTC) - timedelta(seconds=20))
            past = format_utc_iso(datetime.now(UTC) - timedelta(seconds=5))
            with write_transaction(app.state.runtime.session_factory) as db:
                db.execute(
                    update(SessionRecord)
                    .where(SessionRecord.id == sid)
                    .values(created_at=earlier, last_interaction_at=earlier, reauth_at=earlier, absolute_expires_at=past)
                )
            assert (await c_abs.get("/api/v1/auth/me")).status_code == 401


@pytest.mark.asyncio
async def test_login_rate_limiting_returns_429_with_retry_after(app_env) -> None:
    app, _settings = app_env
    async with await make_client(app) as client:
        for _ in range(5):
            r, _ = await login_and_get_csrf(client, "victim@crown.test", "wrong-attempt-passphrase-1")
            assert r.status_code == 401
        r_locked, _ = await login_and_get_csrf(client, "victim@crown.test", "wrong-attempt-passphrase-1")
        assert r_locked.status_code == 429
        assert int(r_locked.headers["retry-after"]) >= 1
