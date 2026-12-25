"""Session/challenge-bound CSRF token derivation and exact Origin enforcement."""

from __future__ import annotations

import hashlib
import hmac

from app.config import KeyRing, Settings

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def derive_csrf_token(
    keyring: KeyRing,
    *,
    scope: str,
    record_id: str,
    csrf_nonce: bytes,
    auth_version: int,
) -> str:
    """Derive a deterministic 64-char hex CSRF token bound to session/challenge ID, nonce, and auth_version."""
    msg = f"{scope}:{record_id}:{auth_version}:".encode("ascii") + csrf_nonce
    return hmac.new(keyring.active.csrf_key, msg, hashlib.sha256).hexdigest()


def verify_csrf_token(
    keyring: KeyRing,
    *,
    provided: str | None,
    scope: str,
    record_id: str,
    csrf_nonce: bytes,
    auth_version: int,
) -> bool:
    """Verify CSRF token against any active/valid key version in constant time."""
    if not provided or len(provided) < 32:
        return False
    msg = f"{scope}:{record_id}:{auth_version}:".encode("ascii") + csrf_nonce
    for ver in keyring.versions:
        expected = hmac.new(keyring.get(ver).csrf_key, msg, hashlib.sha256).hexdigest()
        if hmac.compare_digest(provided, expected):
            return True
    return False


def is_origin_allowed(origin_header: str | None, settings: Settings) -> bool:
    """Exact Origin comparison against CC_UI_ORIGIN (no wildcards, no suffix matches)."""
    if not origin_header:
        return False
    return hmac.compare_digest(origin_header.strip(), settings.cc_ui_origin)
