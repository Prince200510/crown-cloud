"""Authentication, multi-step challenges, sessions, CSRF, reauth, TOTP, and recovery-code routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select, update

from app.api.dependencies import (
    AppRuntime,
    check_state_volume,
    clear_challenge_cookie,
    clear_session_cookie,
    get_runtime,
    load_challenge_with_csrf,
    require_auth,
    require_exact_origin,
    require_fresh_reauth,
    require_mutation_auth,
    set_challenge_cookie,
    set_session_cookie,
)
from app.api.errors import ProblemError, get_request_id
from app.api.schemas.models import (
    AuthenticatedResponse,
    AuthMeResponse,
    ChallengeRequiredResponse,
    ChangePasswordRequest,
    CsrfResponse,
    LoginRequest,
    ReauthRequest,
    RecoveryCodesResponse,
    SessionSummary,
    TotpConfirmRequest,
    TotpConfirmResponse,
    TotpEnrollResponse,
    UserProfile,
    VerifyChallengeRequest,
)
from app.db.engine import read_session, write_transaction
from app.db.models import Challenge, RecoveryCode, SessionRecord, TotpFactor, User, utc_now_iso
from app.db.repositories import user_has_active_totp
from app.security.csrf import derive_csrf_token
from app.security.mfa import (
    create_pending_totp,
    decrypt_totp_seed,
    generate_recovery_codes,
    match_totp_step,
    verify_and_consume_active_totp,
    verify_and_consume_recovery_code,
)
from app.security.passwords import hash_password, normalize_email, validate_new_password, verify_password
from app.security.policy import MASK_TO_STR
from app.security.rate_limits import (
    check_rate_limit,
    clear_rate_limit,
    extract_client_ip,
    hash_ip_bucket,
    record_failure,
)
from app.security.sessions import (
    CHALLENGE_COOKIE_NAME,
    AuthenticatedContext,
    create_challenge,
    create_session,
    reauth_valid_until_iso,
    revoke_all_user_sessions_and_challenges,
    revoke_session,
)
from app.services.audit import record_audit_event

router = APIRouter(prefix="/auth", tags=["Auth"])


def _build_user_profile(user: User, *, totp_enabled: bool) -> UserProfile:
    return UserProfile(
        id=user.id,
        email=user.email,
        role=user.role,  # type: ignore[arg-type]
        capability_mask=MASK_TO_STR[user.capability_mask],  # type: ignore[arg-type]
        totp_enabled=totp_enabled,
        must_change=bool(user.must_change),
    )


def _build_session_summary(sess: SessionRecord, rt: AppRuntime) -> SessionSummary:
    return SessionSummary(
        id=sess.id,
        idle_expires_at=sess.idle_expires_at,
        absolute_expires_at=sess.absolute_expires_at,
        reauth_valid_until=reauth_valid_until_iso(sess, rt.settings),
    )


@router.post("/login", response_model=AuthenticatedResponse | ChallengeRequiredResponse)
async def auth_login(
    body: LoginRequest,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
) -> AuthenticatedResponse | ChallengeRequiredResponse:
    require_exact_origin(request, rt)
    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise ProblemError(415, "unsupported_media_type", "Login accepts application/json only.")
    check_state_volume(rt)

    try:
        _, email_key = normalize_email(str(body.email))
    except ValueError as exc:
        raise ProblemError(422, "validation_error", str(exc)) from exc

    client_ip = extract_client_ip(request, rt.settings)
    ip_bucket = hash_ip_bucket(rt.keyring, client_ip)
    rid = get_request_id(request)

    with read_session(rt.session_factory) as db:
        lock_ip = check_rate_limit(db, scope="login_ip", bucket_key=ip_bucket)
        lock_acc = check_rate_limit(db, scope="login_account", bucket_key=email_key)
        retry_after = max(lock_ip or 0, lock_acc or 0)
        if retry_after > 0:
            raise ProblemError(
                429,
                "rate_limited",
                "Too many attempts. Retry after the indicated delay.",
                headers={"Retry-After": str(retry_after)},
            )
        user = db.execute(select(User).where(User.email_key == email_key)).scalar_one_or_none()
        stored_hash = (
            user.password_hash
            if (user is not None and user.active == 1 and user.deleted_at is None)
            else None
        )

    # Always run Argon2id (real or dummy) off the event loop to prevent account-existence timing leaks
    verify_res = await verify_password(stored_hash, body.password)
    if not verify_res.valid or user is None or user.active != 1 or user.deleted_at is not None:
        with write_transaction(rt.session_factory) as db:
            record_failure(db, scope="login_ip", bucket_key=ip_bucket)
            record_failure(db, scope="login_account", bucket_key=email_key)
            record_audit_event(
                db,
                action="auth.login",
                result="denied",
                actor_id=user.id if user is not None else None,
                target_type="user",
                target_id=user.id if user is not None else None,
                request_id=rid,
                logger=rt.logger,
            )
        raise ProblemError(401, "invalid_credentials", "Invalid email or password.")

    rehashed: str | None = None
    if verify_res.needs_rehash:
        rehashed = await hash_password(body.password)

    with write_transaction(rt.session_factory) as db:
        fresh_user = db.execute(select(User).where(User.id == user.id)).scalar_one()
        if fresh_user.active != 1 or fresh_user.deleted_at is not None:
            raise ProblemError(401, "invalid_credentials", "Invalid email or password.")
        if rehashed is not None:
            fresh_user.password_hash = rehashed
            fresh_user.updated_at = utc_now_iso()
            db.add(fresh_user)

        clear_rate_limit(db, scope="login_account", bucket_key=email_key)
        clear_rate_limit(db, scope="login_ip", bucket_key=ip_bucket)
        has_totp = user_has_active_totp(db, fresh_user.id)

        if has_totp:
            chal, raw_ch = create_challenge(db, user=fresh_user, purpose="mfa_verify", mfa_completed=False)
            csrf_tok = derive_csrf_token(
                rt.keyring,
                scope="challenge",
                record_id=chal.id,
                csrf_nonce=chal.csrf_nonce,
                auth_version=chal.auth_version,
            )
            record_audit_event(
                db,
                action="auth.login_challenge",
                result="success",
                actor_id=fresh_user.id,
                target_type="user",
                target_id=fresh_user.id,
                request_id=rid,
                context={"next_step": "totp_verify"},
                logger=rt.logger,
            )
            clear_session_cookie(response, rt.settings)
            set_challenge_cookie(response, rt.settings, raw_ch)
            return ChallengeRequiredResponse(
                next_step="totp_verify",
                csrf_token=csrf_tok,
                expires_at=chal.expires_at,
            )

        if fresh_user.must_change == 1:
            chal, raw_ch = create_challenge(db, user=fresh_user, purpose="password_change", mfa_completed=False)
            csrf_tok = derive_csrf_token(
                rt.keyring,
                scope="challenge",
                record_id=chal.id,
                csrf_nonce=chal.csrf_nonce,
                auth_version=chal.auth_version,
            )
            record_audit_event(
                db,
                action="auth.login_challenge",
                result="success",
                actor_id=fresh_user.id,
                target_type="user",
                target_id=fresh_user.id,
                request_id=rid,
                context={"next_step": "password_change"},
                logger=rt.logger,
            )
            clear_session_cookie(response, rt.settings)
            set_challenge_cookie(response, rt.settings, raw_ch)
            return ChallengeRequiredResponse(
                next_step="password_change",
                csrf_token=csrf_tok,
                expires_at=chal.expires_at,
            )

        sess, raw_sess = create_session(
            db,
            user=fresh_user,
            settings=rt.settings,
            client_ip=client_ip,
            user_agent=request.headers.get("User-Agent"),
        )
        csrf_tok = derive_csrf_token(
            rt.keyring,
            scope="session",
            record_id=sess.id,
            csrf_nonce=sess.csrf_nonce,
            auth_version=sess.auth_version,
        )
        record_audit_event(
            db,
            action="auth.login",
            result="success",
            actor_id=fresh_user.id,
            target_type="session",
            target_id=sess.id,
            request_id=rid,
            logger=rt.logger,
        )
        clear_challenge_cookie(response, rt.settings)
        set_session_cookie(response, rt.settings, raw_sess)
        return AuthenticatedResponse(
            csrf_token=csrf_tok,
            user=_build_user_profile(fresh_user, totp_enabled=False),
            session=_build_session_summary(sess, rt),
        )


@router.post("/verify", response_model=AuthenticatedResponse | ChallengeRequiredResponse)
async def auth_verify(
    body: VerifyChallengeRequest,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
) -> AuthenticatedResponse | ChallengeRequiredResponse:
    chal, user = load_challenge_with_csrf(request, rt, expected_purpose="mfa_verify")
    client_ip = extract_client_ip(request, rt.settings)
    ip_bucket = hash_ip_bucket(rt.keyring, client_ip)
    rid = get_request_id(request)

    with read_session(rt.session_factory) as db:
        lock_u = check_rate_limit(db, scope="mfa_user", bucket_key=user.id)
        lock_ip = check_rate_limit(db, scope="mfa_ip", bucket_key=ip_bucket)
        retry_after = max(lock_u or 0, lock_ip or 0)
        if retry_after > 0:
            raise ProblemError(
                429,
                "rate_limited",
                "Too many attempts. Retry after the indicated delay.",
                headers={"Retry-After": str(retry_after)},
            )

    used_recovery = False
    with write_transaction(rt.session_factory) as db:
        # Atomically verify TOTP or single-use recovery code inside BEGIN IMMEDIATE
        ok = verify_and_consume_active_totp(db, rt.keyring, user_id=user.id, code=body.code)
        if not ok:
            ok = verify_and_consume_recovery_code(db, user_id=user.id, raw_code=body.code)
            used_recovery = ok
        if not ok:
            record_failure(db, scope="mfa_user", bucket_key=user.id)
            record_failure(db, scope="mfa_ip", bucket_key=ip_bucket)
            record_audit_event(
                db,
                action="auth.mfa_verify",
                result="denied",
                actor_id=user.id,
                target_type="user",
                target_id=user.id,
                request_id=rid,
                logger=rt.logger,
            )
            raise ProblemError(401, "invalid_mfa_code", "Invalid or already used verification code.")

        now = utc_now_iso()
        res = db.execute(
            update(Challenge)
            .where(Challenge.id == chal.id, Challenge.consumed_at.is_(None), Challenge.revoked_at.is_(None))
            .values(consumed_at=now)
        )
        if res.rowcount != 1:
            raise ProblemError(401, "challenge_invalid", "Authentication challenge was already consumed.")

        clear_rate_limit(db, scope="mfa_user", bucket_key=user.id)
        clear_rate_limit(db, scope="mfa_ip", bucket_key=ip_bucket)
        fresh_user = db.execute(select(User).where(User.id == user.id)).scalar_one()

        if used_recovery:
            record_audit_event(
                db,
                action="auth.recovery_code_used",
                result="success",
                actor_id=fresh_user.id,
                target_type="user",
                target_id=fresh_user.id,
                request_id=rid,
                logger=rt.logger,
            )

        if fresh_user.must_change == 1:
            next_chal, raw_ch = create_challenge(db, user=fresh_user, purpose="password_change", mfa_completed=True)
            csrf_tok = derive_csrf_token(
                rt.keyring,
                scope="challenge",
                record_id=next_chal.id,
                csrf_nonce=next_chal.csrf_nonce,
                auth_version=next_chal.auth_version,
            )
            set_challenge_cookie(response, rt.settings, raw_ch)
            return ChallengeRequiredResponse(
                next_step="password_change",
                csrf_token=csrf_tok,
                expires_at=next_chal.expires_at,
            )

        sess, raw_sess = create_session(
            db,
            user=fresh_user,
            settings=rt.settings,
            client_ip=client_ip,
            user_agent=request.headers.get("User-Agent"),
        )
        csrf_tok = derive_csrf_token(
            rt.keyring,
            scope="session",
            record_id=sess.id,
            csrf_nonce=sess.csrf_nonce,
            auth_version=sess.auth_version,
        )
        record_audit_event(
            db,
            action="auth.mfa_verify",
            result="success",
            actor_id=fresh_user.id,
            target_type="session",
            target_id=sess.id,
            request_id=rid,
            context={"method": "recovery_code" if used_recovery else "totp"},
            logger=rt.logger,
        )
        clear_challenge_cookie(response, rt.settings)
        set_session_cookie(response, rt.settings, raw_sess)
        return AuthenticatedResponse(
            csrf_token=csrf_tok,
            user=_build_user_profile(fresh_user, totp_enabled=True),
            session=_build_session_summary(sess, rt),
        )


@router.post("/change-password", response_model=AuthenticatedResponse)
async def auth_change_password(
    body: ChangePasswordRequest,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
) -> AuthenticatedResponse:
    rid = get_request_id(request)
    client_ip = extract_client_ip(request, rt.settings)
    has_ch = CHALLENGE_COOKIE_NAME in request.cookies

    chal: Challenge | None = None
    if has_ch:
        chal, user = load_challenge_with_csrf(request, rt, expected_purpose="password_change")
    else:
        ctx = require_mutation_auth(request, rt, require_auth(request, rt))
        user = ctx.user
        if not body.current_password:
            raise ProblemError(
                422,
                "validation_error",
                "Current password is required.",
                errors=[{"field": "current_password", "code": "missing", "message": "Current password is required."}],
            )
        cur_ok = await verify_password(user.password_hash, body.current_password)
        if not cur_ok.valid:
            raise ProblemError(401, "invalid_credentials", "Current password is incorrect.")

    pw_errors = validate_new_password(body.new_password, email=user.email)
    if pw_errors:
        raise ProblemError(
            422,
            "weak_password",
            "Password does not meet security requirements.",
            errors=[{"field": "new_password", "code": "weak_password", "message": msg} for msg in pw_errors],
        )

    new_hash = await hash_password(body.new_password)
    now = utc_now_iso()

    with write_transaction(rt.session_factory) as db:
        fresh_user = db.execute(select(User).where(User.id == user.id)).scalar_one()
        if fresh_user.active != 1 or fresh_user.deleted_at is not None:
            raise ProblemError(401, "session_invalid", "Account is not active.")
        if chal is not None:
            res = db.execute(
                update(Challenge)
                .where(Challenge.id == chal.id, Challenge.consumed_at.is_(None), Challenge.revoked_at.is_(None))
                .values(consumed_at=now)
            )
            if res.rowcount != 1:
                raise ProblemError(401, "challenge_invalid", "Authentication challenge was already consumed.")

        fresh_user.password_hash = new_hash
        fresh_user.must_change = 0
        fresh_user.auth_version += 1
        fresh_user.updated_at = now
        db.add(fresh_user)

        revoke_all_user_sessions_and_challenges(db, fresh_user.id, reason="password_changed")
        sess, raw_sess = create_session(
            db,
            user=fresh_user,
            settings=rt.settings,
            client_ip=client_ip,
            user_agent=request.headers.get("User-Agent"),
        )
        csrf_tok = derive_csrf_token(
            rt.keyring,
            scope="session",
            record_id=sess.id,
            csrf_nonce=sess.csrf_nonce,
            auth_version=sess.auth_version,
        )
        totp_on = user_has_active_totp(db, fresh_user.id)
        record_audit_event(
            db,
            action="auth.password_changed",
            result="success",
            actor_id=fresh_user.id,
            target_type="user",
            target_id=fresh_user.id,
            request_id=rid,
            logger=rt.logger,
        )
        clear_challenge_cookie(response, rt.settings)
        set_session_cookie(response, rt.settings, raw_sess)
        return AuthenticatedResponse(
            csrf_token=csrf_tok,
            user=_build_user_profile(fresh_user, totp_enabled=totp_on),
            session=_build_session_summary(sess, rt),
        )


@router.post("/logout", status_code=204)
async def auth_logout(
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> Response:
    rid = get_request_id(request)
    with write_transaction(rt.session_factory) as db:
        revoke_session(db, ctx.session.id, reason="logout")
        record_audit_event(
            db,
            action="auth.logout",
            result="success",
            actor_id=ctx.user.id,
            target_type="session",
            target_id=ctx.session.id,
            request_id=rid,
            logger=rt.logger,
        )
    clear_session_cookie(response, rt.settings)
    clear_challenge_cookie(response, rt.settings)
    response.status_code = 204
    return response


@router.post("/reauth", response_model=AuthenticatedResponse)
async def auth_reauth(
    body: ReauthRequest,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> AuthenticatedResponse:
    rid = get_request_id(request)
    client_ip = extract_client_ip(request, rt.settings)

    with read_session(rt.session_factory) as db:
        lock_u = check_rate_limit(db, scope="reauth_user", bucket_key=ctx.user.id)
        if lock_u:
            raise ProblemError(
                429,
                "rate_limited",
                "Too many attempts. Retry after the indicated delay.",
                headers={"Retry-After": str(lock_u)},
            )
        has_totp = user_has_active_totp(db, ctx.user.id)

    pw_ok = await verify_password(ctx.user.password_hash, body.password)
    if not pw_ok.valid:
        with write_transaction(rt.session_factory) as db:
            record_failure(db, scope="reauth_user", bucket_key=ctx.user.id)
            record_audit_event(
                db,
                action="auth.reauth",
                result="denied",
                actor_id=ctx.user.id,
                target_type="user",
                target_id=ctx.user.id,
                request_id=rid,
                logger=rt.logger,
            )
        raise ProblemError(401, "invalid_credentials", "Re-authentication failed.")

    with write_transaction(rt.session_factory) as db:
        if has_totp:
            if not body.totp_code:
                raise ProblemError(401, "mfa_required", "Current TOTP or recovery code is required.")
            mfa_ok = verify_and_consume_active_totp(db, rt.keyring, user_id=ctx.user.id, code=body.totp_code)
            if not mfa_ok:
                mfa_ok = verify_and_consume_recovery_code(db, user_id=ctx.user.id, raw_code=body.totp_code)
            if not mfa_ok:
                record_failure(db, scope="reauth_user", bucket_key=ctx.user.id)
                raise ProblemError(401, "invalid_mfa_code", "Invalid verification code.")

        clear_rate_limit(db, scope="reauth_user", bucket_key=ctx.user.id)
        revoke_session(db, ctx.session.id, reason="reauth_rotated")
        fresh_user = db.execute(select(User).where(User.id == ctx.user.id)).scalar_one()
        new_sess, raw_sess = create_session(
            db,
            user=fresh_user,
            settings=rt.settings,
            client_ip=client_ip,
            user_agent=request.headers.get("User-Agent"),
        )
        csrf_tok = derive_csrf_token(
            rt.keyring,
            scope="session",
            record_id=new_sess.id,
            csrf_nonce=new_sess.csrf_nonce,
            auth_version=new_sess.auth_version,
        )
        record_audit_event(
            db,
            action="auth.reauth",
            result="success",
            actor_id=fresh_user.id,
            target_type="session",
            target_id=new_sess.id,
            request_id=rid,
            logger=rt.logger,
        )
        set_session_cookie(response, rt.settings, raw_sess)
        return AuthenticatedResponse(
            csrf_token=csrf_tok,
            user=_build_user_profile(fresh_user, totp_enabled=has_totp),
            session=_build_session_summary(new_sess, rt),
        )


@router.get("/me", response_model=AuthMeResponse)
async def auth_me(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> AuthMeResponse:
    with read_session(rt.session_factory) as db:
        totp_on = user_has_active_totp(db, ctx.user.id)
    return AuthMeResponse(
        user=_build_user_profile(ctx.user, totp_enabled=totp_on),
        session=_build_session_summary(ctx.session, rt),
    )


@router.get("/csrf", response_model=CsrfResponse)
async def auth_csrf(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> CsrfResponse:
    tok = derive_csrf_token(
        rt.keyring,
        scope="session",
        record_id=ctx.session.id,
        csrf_nonce=ctx.session.csrf_nonce,
        auth_version=ctx.session.auth_version,
    )
    return CsrfResponse(csrf_token=tok)


# ==========================================================================
# MFA Routes
# ==========================================================================
@router.post("/totp/enroll", response_model=TotpEnrollResponse, status_code=201, tags=["MFA"])
async def totp_enroll(
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_fresh_reauth),
) -> TotpEnrollResponse:
    rid = get_request_id(request)
    with write_transaction(rt.session_factory) as db:
        factor, secret_b32, uri = create_pending_totp(
            db,
            rt.keyring,
            user_id=ctx.user.id,
            user_email=ctx.user.email,
        )
        record_audit_event(
            db,
            action="mfa.totp_enroll_started",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=ctx.user.id,
            request_id=rid,
            logger=rt.logger,
        )
    return TotpEnrollResponse(
        factor_id=factor.id,
        otpauth_uri=uri,
        secret_base32=secret_b32,
    )


@router.post("/totp/confirm", response_model=TotpConfirmResponse, tags=["MFA"])
async def totp_confirm(
    body: TotpConfirmRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_fresh_reauth),
) -> TotpConfirmResponse:
    rid = get_request_id(request)
    now = utc_now_iso()
    with write_transaction(rt.session_factory) as db:
        pending = db.execute(
            select(TotpFactor).where(
                TotpFactor.id == body.factor_id,
                TotpFactor.user_id == ctx.user.id,
                TotpFactor.status == "pending",
            )
        ).scalar_one_or_none()
        if pending is None:
            raise ProblemError(404, "not_found", "Pending TOTP enrollment not found.")

        seed_b32 = decrypt_totp_seed(rt.keyring, factor=pending)
        step = match_totp_step(seed_b32, body.code)
        if step is None:
            record_audit_event(
                db,
                action="mfa.totp_confirm",
                result="denied",
                actor_id=ctx.user.id,
                target_type="user",
                target_id=ctx.user.id,
                request_id=rid,
                logger=rt.logger,
            )
            raise ProblemError(422, "invalid_totp_code", "Verification code is invalid.")

        # Disable any prior active factor before activating replacement
        db.execute(
            update(TotpFactor)
            .where(TotpFactor.user_id == ctx.user.id, TotpFactor.status == "active")
            .values(status="disabled", disabled_at=now)
        )
        pending.status = "active"
        pending.confirmed_at = now
        pending.last_used_step = step
        db.add(pending)

        codes = generate_recovery_codes(db, user_id=ctx.user.id)
        record_audit_event(
            db,
            action="mfa.totp_confirmed",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=ctx.user.id,
            request_id=rid,
            logger=rt.logger,
        )
    return TotpConfirmResponse(recovery_codes=codes)


@router.post("/totp/disable", status_code=204, tags=["MFA"])
async def totp_disable(
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_fresh_reauth),
) -> Response:
    rid = get_request_id(request)
    client_ip = extract_client_ip(request, rt.settings)
    now = utc_now_iso()
    with write_transaction(rt.session_factory) as db:
        active_factor = db.execute(
            select(TotpFactor).where(TotpFactor.user_id == ctx.user.id, TotpFactor.status == "active")
        ).scalar_one_or_none()
        if active_factor is None:
            raise ProblemError(409, "totp_not_enabled", "TOTP is not currently enabled.")

        active_factor.status = "disabled"
        active_factor.disabled_at = now
        db.add(active_factor)
        db.execute(
            update(RecoveryCode)
            .where(RecoveryCode.user_id == ctx.user.id, RecoveryCode.used_at.is_(None), RecoveryCode.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        fresh_user = db.execute(select(User).where(User.id == ctx.user.id)).scalar_one()
        fresh_user.auth_version += 1
        fresh_user.updated_at = now
        db.add(fresh_user)
        revoke_all_user_sessions_and_challenges(db, fresh_user.id, reason="totp_disabled")
        _, raw_sess = create_session(
            db,
            user=fresh_user,
            settings=rt.settings,
            client_ip=client_ip,
            user_agent=request.headers.get("User-Agent"),
        )
        record_audit_event(
            db,
            action="mfa.totp_disabled",
            result="success",
            actor_id=fresh_user.id,
            target_type="user",
            target_id=fresh_user.id,
            request_id=rid,
            logger=rt.logger,
        )
    set_session_cookie(response, rt.settings, raw_sess)
    response.status_code = 204
    return response


@router.post("/recovery-codes/rotate", response_model=RecoveryCodesResponse, tags=["MFA"])
async def recovery_codes_rotate(
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_fresh_reauth),
) -> RecoveryCodesResponse:
    rid = get_request_id(request)
    with write_transaction(rt.session_factory) as db:
        if not user_has_active_totp(db, ctx.user.id):
            raise ProblemError(409, "totp_not_enabled", "Enable TOTP before rotating recovery codes.")
        codes = generate_recovery_codes(db, user_id=ctx.user.id)
        record_audit_event(
            db,
            action="mfa.recovery_codes_rotated",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=ctx.user.id,
            request_id=rid,
            logger=rt.logger,
        )
    return RecoveryCodesResponse(recovery_codes=codes)
