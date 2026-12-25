"""Restart-safe SQLite-backed rate limiting with progressive delays and trusted proxy IP extraction."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import KeyRing, Settings
from app.db.models import AuthRateLimit, format_utc_iso, parse_utc_iso

WINDOW_SECONDS = 900  # 15-minute sliding window


def extract_client_ip(request: Request, settings: Settings) -> str:
    """Trust CF-Connecting-IP / X-Forwarded-For only when peer address is in CC_TRUSTED_PROXY_IPS."""
    peer = request.client.host if request.client else "127.0.0.1"
    if peer in settings.trusted_proxy_ips:
        cf_ip = request.headers.get("CF-Connecting-IP")
        if cf_ip and cf_ip.strip():
            return cf_ip.strip()
        xff = request.headers.get("X-Forwarded-For")
        if xff and xff.strip():
            return xff.split(",")[0].strip()
    return peer


def hash_ip_bucket(keyring: KeyRing, ip: str) -> str:
    return hmac.new(keyring.active.csrf_key, f"ip:{ip}".encode(), hashlib.sha256).hexdigest()


def check_rate_limit(db: Session, *, scope: str, bucket_key: str) -> int | None:
    """Return Retry-After seconds if bucket is currently locked, else None."""
    row = db.execute(
        select(AuthRateLimit).where(AuthRateLimit.scope == scope, AuthRateLimit.bucket_key == bucket_key)
    ).scalar_one_or_none()
    if row is None or row.locked_until is None:
        return None
    now = datetime.now(UTC)
    locked_dt = parse_utc_iso(row.locked_until)
    if now < locked_dt:
        return max(1, int((locked_dt - now).total_seconds()) + 1)
    return None


def record_failure(db: Session, *, scope: str, bucket_key: str) -> int | None:
    """Increment failure counter and apply progressive lockout thresholds; returns lock seconds if locked."""
    now = datetime.now(UTC)
    now_iso = format_utc_iso(now)
    row = db.execute(
        select(AuthRateLimit).where(AuthRateLimit.scope == scope, AuthRateLimit.bucket_key == bucket_key)
    ).scalar_one_or_none()

    if row is None:
        row = AuthRateLimit(
            scope=scope,
            bucket_key=bucket_key,
            failure_count=1,
            window_started_at=now_iso,
            locked_until=None,
            updated_at=now_iso,
        )
        db.add(row)
        return None

    win_dt = parse_utc_iso(row.window_started_at)
    if (now - win_dt).total_seconds() > WINDOW_SECONDS:
        row.failure_count = 1
        row.window_started_at = now_iso
        row.locked_until = None
        row.updated_at = now_iso
        db.add(row)
        return None

    row.failure_count += 1
    row.updated_at = now_iso
    lock_seconds: int | None = None
    if row.failure_count >= 12:
        lock_seconds = 600
    elif row.failure_count >= 8:
        lock_seconds = 120
    elif row.failure_count >= 5:
        lock_seconds = 30
    if lock_seconds is not None:
        row.locked_until = format_utc_iso(now + timedelta(seconds=lock_seconds))
    db.add(row)
    return lock_seconds


def clear_rate_limit(db: Session, *, scope: str, bucket_key: str) -> None:
    db.execute(
        delete(AuthRateLimit).where(AuthRateLimit.scope == scope, AuthRateLimit.bucket_key == bucket_key)
    )
