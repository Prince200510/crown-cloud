"""Opaque 256-bit session and multi-step challenge lifecycle management."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Challenge, SessionRecord, User, format_utc_iso, parse_utc_iso, utc_now_iso

SESSION_COOKIE_NAME = "__Host-cc"
CHALLENGE_COOKIE_NAME = "__Host-cc_ch"
CHALLENGE_TTL_SECONDS = 300


def generate_opaque_token() -> tuple[str, bytes]:
    """Return (raw_256bit_hex_token, sha256_digest_32bytes)."""
    raw = secrets.token_hex(32)
    return raw, hashlib.sha256(raw.encode("ascii")).digest()


def digest_token(raw_token: str) -> bytes:
    return hashlib.sha256(raw_token.encode("ascii")).digest()


@dataclass(frozen=True, slots=True)
class AuthenticatedContext:
    user: User
    session: SessionRecord


def create_session(
    db: Session,
    *,
    user: User,
    settings: Settings,
    client_ip: str | None,
    user_agent: str | None,
) -> tuple[SessionRecord, str]:
    now_dt = datetime.now(UTC)
    now_iso = format_utc_iso(now_dt)
    idle_exp = format_utc_iso(now_dt + timedelta(seconds=settings.cc_session_idle_seconds))
    abs_exp = format_utc_iso(now_dt + timedelta(seconds=settings.cc_session_max_seconds))
    raw_token, token_digest = generate_opaque_token()
    ua_hash = hashlib.sha256(user_agent.encode("utf-8", errors="ignore")).hexdigest()[:32] if user_agent else None

    rec = SessionRecord(
        id=str(uuid.uuid4()),
        token_digest=token_digest,
        user_id=user.id,
        auth_version=user.auth_version,
        csrf_nonce=secrets.token_bytes(32),
        created_at=now_iso,
        last_interaction_at=now_iso,
        reauth_at=now_iso,
        idle_expires_at=idle_exp,
        absolute_expires_at=abs_exp,
        created_ip=client_ip,
        user_agent_hash=ua_hash,
    )
    db.add(rec)
    return rec, raw_token


def create_challenge(
    db: Session,
    *,
    user: User,
    purpose: str,
    mfa_completed: bool = False,
) -> tuple[Challenge, str]:
    now_dt = datetime.now(UTC)
    raw_token, token_digest = generate_opaque_token()
    rec = Challenge(
        id=str(uuid.uuid4()),
        token_digest=token_digest,
        user_id=user.id,
        purpose=purpose,
        mfa_completed=1 if mfa_completed else 0,
        auth_version=user.auth_version,
        csrf_nonce=secrets.token_bytes(32),
        created_at=format_utc_iso(now_dt),
        expires_at=format_utc_iso(now_dt + timedelta(seconds=CHALLENGE_TTL_SECONDS)),
    )
    db.add(rec)
    return rec, raw_token


def load_valid_session(
    db: Session,
    *,
    raw_token: str | None,
    settings: Settings,
    extend_idle: bool,
) -> AuthenticatedContext | None:
    if not raw_token:
        return None
    digest = digest_token(raw_token)
    row = db.execute(
        select(SessionRecord, User)
        .join(User, User.id == SessionRecord.user_id)
        .where(SessionRecord.token_digest == digest)
    ).first()
    if row is None:
        return None
    sess, user = row
    now_dt = datetime.now(UTC)
    now_iso = format_utc_iso(now_dt)

    if sess.revoked_at is not None:
        return None
    if user.active != 1 or user.deleted_at is not None or user.must_change != 0:
        return None
    if sess.auth_version != user.auth_version:
        return None
    if now_iso >= sess.idle_expires_at or now_iso >= sess.absolute_expires_at:
        return None

    if extend_idle:
        abs_dt = parse_utc_iso(sess.absolute_expires_at)
        new_idle_dt = min(abs_dt, now_dt + timedelta(seconds=settings.cc_session_idle_seconds))
        sess.last_interaction_at = now_iso
        sess.idle_expires_at = format_utc_iso(new_idle_dt)
        db.add(sess)

    return AuthenticatedContext(user=user, session=sess)


def load_valid_challenge(
    db: Session,
    *,
    raw_token: str | None,
    expected_purpose: str,
) -> tuple[Challenge, User] | None:
    if not raw_token:
        return None
    digest = digest_token(raw_token)
    row = db.execute(
        select(Challenge, User)
        .join(User, User.id == Challenge.user_id)
        .where(Challenge.token_digest == digest)
    ).first()
    if row is None:
        return None
    chal, user = row
    now_iso = utc_now_iso()
    if chal.purpose != expected_purpose:
        return None
    if chal.consumed_at is not None or chal.revoked_at is not None:
        return None
    if now_iso >= chal.expires_at:
        return None
    if user.active != 1 or user.deleted_at is not None:
        return None
    if chal.auth_version != user.auth_version:
        return None
    return chal, user


def is_reauth_fresh(sess: SessionRecord, settings: Settings) -> bool:
    reauth_dt = parse_utc_iso(sess.reauth_at)
    return (datetime.now(UTC) - reauth_dt).total_seconds() <= settings.cc_reauth_window_seconds


def reauth_valid_until_iso(sess: SessionRecord, settings: Settings) -> str:
    reauth_dt = parse_utc_iso(sess.reauth_at)
    return format_utc_iso(reauth_dt + timedelta(seconds=settings.cc_reauth_window_seconds))


def revoke_session(db: Session, session_id: str, reason: str) -> None:
    now_iso = utc_now_iso()
    db.execute(
        update(SessionRecord)
        .where(SessionRecord.id == session_id, SessionRecord.revoked_at.is_(None))
        .values(revoked_at=now_iso, revoked_reason=reason)
    )


def revoke_all_user_sessions_and_challenges(
    db: Session,
    user_id: str,
    reason: str,
    *,
    exclude_session_id: str | None = None,
) -> None:
    now_iso = utc_now_iso()
    stmt = update(SessionRecord).where(
        SessionRecord.user_id == user_id,
        SessionRecord.revoked_at.is_(None),
    )
    if exclude_session_id:
        stmt = stmt.where(SessionRecord.id != exclude_session_id)
    db.execute(stmt.values(revoked_at=now_iso, revoked_reason=reason))
    db.execute(
        update(Challenge)
        .where(
            Challenge.user_id == user_id,
            Challenge.consumed_at.is_(None),
            Challenge.revoked_at.is_(None),
        )
        .values(revoked_at=now_iso)
    )
