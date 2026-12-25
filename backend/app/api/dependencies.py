"""FastAPI dependencies: state container, cookie management, auth, CSRF, Origin, fresh reauth, and volume checks."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import Depends, Request, Response
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.errors import ProblemError
from app.config import KeyRing, Settings
from app.db.engine import write_transaction
from app.db.models import Challenge, User
from app.security.csrf import is_origin_allowed, verify_csrf_token
from app.security.sessions import (
    CHALLENGE_COOKIE_NAME,
    CHALLENGE_TTL_SECONDS,
    SESSION_COOKIE_NAME,
    AuthenticatedContext,
    is_reauth_fresh,
    load_valid_challenge,
    load_valid_session,
)
from app.services.metrics import AppTransferCounters
from app.storage.transfers import UploadLockManager
from app.storage.volume import VolumeHealth, check_volume_health


@dataclass
class AppRuntime:
    settings: Settings
    keyring: KeyRing
    engine: Engine
    session_factory: sessionmaker[Session]
    store_uuid: str
    logger: logging.Logger
    upload_locks: UploadLockManager
    transfer_counters: AppTransferCounters


def get_runtime(request: Request) -> AppRuntime:
    rt = getattr(request.app.state, "runtime", None)
    if rt is None:
        raise ProblemError(503, "service_unavailable", "Service is temporarily unavailable.")
    return rt


def set_session_cookie(response: Response, settings: Settings, raw_token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=settings.cc_session_max_seconds,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def set_challenge_cookie(response: Response, settings: Settings, raw_token: str) -> None:
    response.set_cookie(
        key=CHALLENGE_COOKIE_NAME,
        value=raw_token,
        max_age=CHALLENGE_TTL_SECONDS,
        path="/api/v1/auth",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def clear_challenge_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=CHALLENGE_COOKIE_NAME,
        path="/api/v1/auth",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def require_exact_origin(request: Request, rt: AppRuntime = Depends(get_runtime)) -> None:
    origin = request.headers.get("Origin")
    if not is_origin_allowed(origin, rt.settings):
        raise ProblemError(403, "origin_forbidden", "Request origin is not permitted.")


def check_state_volume(rt: AppRuntime) -> VolumeHealth:
    health = check_volume_health(rt.settings, rt.store_uuid, check_objects=False)
    if not health.state_ok:
        raise ProblemError(503, "service_unavailable", "Service is temporarily unavailable.")
    return health


def require_objects_volume(rt: AppRuntime = Depends(get_runtime)) -> VolumeHealth:
    health = check_volume_health(rt.settings, rt.store_uuid, check_objects=True)
    if not health.state_ok:
        raise ProblemError(503, "service_unavailable", "Service is temporarily unavailable.")
    if not health.objects_ok:
        raise ProblemError(503, "storage_unavailable", "Storage volume is currently unavailable.")
    return health


def _authenticate(request: Request, rt: AppRuntime, *, extend_idle: bool) -> AuthenticatedContext:
    check_state_volume(rt)
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_token:
        raise ProblemError(401, "authentication_required", "Authentication is required.")
    if extend_idle:
        with write_transaction(rt.session_factory) as db:
            ctx = load_valid_session(db, raw_token=raw_token, settings=rt.settings, extend_idle=True)
    else:
        session = rt.session_factory()
        try:
            ctx = load_valid_session(session, raw_token=raw_token, settings=rt.settings, extend_idle=False)
        finally:
            session.close()
    if ctx is None:
        raise ProblemError(401, "session_invalid", "Session is missing, expired, or revoked.")
    request.state.actor_id = ctx.user.id
    return ctx


def require_auth(request: Request, rt: AppRuntime = Depends(get_runtime)) -> AuthenticatedContext:
    """Require active full session and extend idle timeout."""
    return _authenticate(request, rt, extend_idle=True)


def require_heartbeat_auth(request: Request, rt: AppRuntime = Depends(get_runtime)) -> AuthenticatedContext:
    """Require active full session WITHOUT extending idle timeout (for background polling)."""
    return _authenticate(request, rt, extend_idle=False)


def require_mutation_auth(
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> AuthenticatedContext:
    """Require exact Origin, active full session, and valid session-bound X-CSRF-Token."""
    require_exact_origin(request, rt)
    token = request.headers.get("X-CSRF-Token")
    if not verify_csrf_token(
        rt.keyring,
        provided=token,
        scope="session",
        record_id=ctx.session.id,
        csrf_nonce=ctx.session.csrf_nonce,
        auth_version=ctx.session.auth_version,
    ):
        raise ProblemError(403, "csrf_failed", "Missing or invalid CSRF token.")
    return ctx


def require_fresh_reauth(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> AuthenticatedContext:
    if not is_reauth_fresh(ctx.session, rt.settings):
        raise ProblemError(403, "reauth_required", "Fresh authentication is required for this action.")
    return ctx


def require_admin(ctx: AuthenticatedContext = Depends(require_auth)) -> AuthenticatedContext:
    if ctx.user.role != "admin":
        raise ProblemError(403, "admin_required", "Administrator privileges are required.")
    return ctx


def require_admin_mutation(ctx: AuthenticatedContext = Depends(require_mutation_auth)) -> AuthenticatedContext:
    if ctx.user.role != "admin":
        raise ProblemError(403, "admin_required", "Administrator privileges are required.")
    return ctx


def require_admin_fresh(ctx: AuthenticatedContext = Depends(require_fresh_reauth)) -> AuthenticatedContext:
    if ctx.user.role != "admin":
        raise ProblemError(403, "admin_required", "Administrator privileges are required.")
    return ctx


def load_challenge_with_csrf(
    request: Request,
    rt: AppRuntime,
    *,
    expected_purpose: str,
) -> tuple[Challenge, User]:
    require_exact_origin(request, rt)
    check_state_volume(rt)
    raw = request.cookies.get(CHALLENGE_COOKIE_NAME)
    session = rt.session_factory()
    try:
        loaded = load_valid_challenge(session, raw_token=raw, expected_purpose=expected_purpose)
    finally:
        session.close()
    if loaded is None:
        raise ProblemError(401, "challenge_invalid", "Authentication challenge is missing, expired, or consumed.")
    chal, user = loaded
    token = request.headers.get("X-CSRF-Token")
    if not verify_csrf_token(
        rt.keyring,
        provided=token,
        scope="challenge",
        record_id=chal.id,
        csrf_nonce=chal.csrf_nonce,
        auth_version=chal.auth_version,
    ):
        raise ProblemError(403, "csrf_failed", "Missing or invalid CSRF token.")
    return chal, user
