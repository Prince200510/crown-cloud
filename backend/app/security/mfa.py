"""TOTP (RFC 6238 via PyOTP), AES-256-GCM seed encryption, atomic replay protection, and recovery codes."""

from __future__ import annotations

import secrets
import time
import uuid

import pyotp
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import KeyRing
from app.db.models import RecoveryCode, TotpFactor, utc_now_iso
from app.security.passwords import hash_password_sync, verify_password_sync

CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
RECOVERY_CODE_COUNT = 10
TOTP_ISSUER = "CrownCloud"
TOTP_PERIOD = 30
TOTP_DIGITS = 6
TOTP_SKEW_STEPS = 1


def _aad(user_id: str, factor_id: str) -> bytes:
    return f"crowncloud:totp:{user_id}:{factor_id}".encode()


def encrypt_totp_seed(keyring: KeyRing, *, user_id: str, factor_id: str, seed_b32: str) -> tuple[bytes, bytes, int]:
    km = keyring.active
    nonce = secrets.token_bytes(12)
    ct = AESGCM(km.aead_key).encrypt(nonce, seed_b32.encode("ascii"), _aad(user_id, factor_id))
    return ct, nonce, km.version


def decrypt_totp_seed(keyring: KeyRing, *, factor: TotpFactor) -> str:
    km = keyring.get(factor.key_version)
    pt = AESGCM(km.aead_key).decrypt(factor.nonce, factor.encrypted_seed, _aad(factor.user_id, factor.id))
    return pt.decode("ascii")


def create_pending_totp(
    db: Session,
    keyring: KeyRing,
    *,
    user_id: str,
    user_email: str,
) -> tuple[TotpFactor, str, str]:
    """Create or replace a pending TOTP factor; returns (factor, secret_base32, otpauth_uri)."""
    now = utc_now_iso()
    # Replace any existing unconfirmed pending factor
    db.execute(
        update(TotpFactor)
        .where(TotpFactor.user_id == user_id, TotpFactor.status == "pending")
        .values(status="disabled", disabled_at=now)
    )
    factor_id = str(uuid.uuid4())
    secret_b32 = pyotp.random_base32(length=32)  # 160-bit seed
    ct, nonce, key_ver = encrypt_totp_seed(keyring, user_id=user_id, factor_id=factor_id, seed_b32=secret_b32)
    factor = TotpFactor(
        id=factor_id,
        user_id=user_id,
        encrypted_seed=ct,
        nonce=nonce,
        key_version=key_ver,
        digits=TOTP_DIGITS,
        period_seconds=TOTP_PERIOD,
        algorithm="SHA1",
        status="pending",
        created_at=now,
    )
    db.add(factor)
    totp = pyotp.TOTP(secret_b32, digits=TOTP_DIGITS, interval=TOTP_PERIOD)
    uri = totp.provisioning_uri(name=user_email, issuer_name=TOTP_ISSUER)
    return factor, secret_b32, uri


def match_totp_step(seed_b32: str, code: str, *, now_ts: float | None = None) -> int | None:
    """Return matched 30s time step within ±1 skew window, or None if invalid."""
    normalized = code.strip().replace(" ", "")
    if len(normalized) != TOTP_DIGITS or not normalized.isdigit():
        return None
    ts = time.time() if now_ts is None else now_ts
    base_step = int(ts // TOTP_PERIOD)
    totp = pyotp.TOTP(seed_b32, digits=TOTP_DIGITS, interval=TOTP_PERIOD)
    for delta in range(-TOTP_SKEW_STEPS, TOTP_SKEW_STEPS + 1):
        step = base_step + delta
        if step < 0:
            continue
        expected = totp.at(step * TOTP_PERIOD)
        if secrets.compare_digest(expected, normalized):
            return step
    return None


def verify_and_consume_active_totp(
    db: Session,
    keyring: KeyRing,
    *,
    user_id: str,
    code: str,
    now_ts: float | None = None,
) -> bool:
    """Verify active TOTP and atomically advance last_used_step to block replay."""
    factor = db.execute(
        select(TotpFactor).where(TotpFactor.user_id == user_id, TotpFactor.status == "active")
    ).scalar_one_or_none()
    if factor is None:
        return False
    seed_b32 = decrypt_totp_seed(keyring, factor=factor)
    step = match_totp_step(seed_b32, code, now_ts=now_ts)
    if step is None:
        return False
    res = db.execute(
        update(TotpFactor)
        .where(
            TotpFactor.id == factor.id,
            TotpFactor.status == "active",
            (TotpFactor.last_used_step.is_(None)) | (TotpFactor.last_used_step < step),
        )
        .values(last_used_step=step)
    )
    return res.rowcount == 1


def generate_recovery_codes(db: Session, *, user_id: str) -> list[str]:
    """Revoke prior unused recovery codes and issue 10 high-entropy single-use codes (returned once)."""
    now = utc_now_iso()
    db.execute(
        update(RecoveryCode)
        .where(
            RecoveryCode.user_id == user_id,
            RecoveryCode.used_at.is_(None),
            RecoveryCode.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    batch_id = str(uuid.uuid4())
    used_prefixes: set[str] = set()
    plaintext_codes: list[str] = []
    for _ in range(RECOVERY_CODE_COUNT):
        while True:
            chars = "".join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(16))
            prefix = chars[:4]
            if prefix not in used_prefixes:
                used_prefixes.add(prefix)
                break
        formatted = f"{chars[0:4]}-{chars[4:8]}-{chars[8:12]}-{chars[12:16]}"
        plaintext_codes.append(formatted)
        db.add(
            RecoveryCode(
                id=str(uuid.uuid4()),
                user_id=user_id,
                batch_id=batch_id,
                code_prefix=prefix,
                code_hash=hash_password_sync(chars),
                created_at=now,
            )
        )
    return plaintext_codes


def normalize_recovery_code(raw: str) -> str | None:
    cleaned = raw.strip().upper().replace("-", "").replace(" ", "")
    if len(cleaned) != 16:
        return None
    if any(ch not in CROCKFORD_ALPHABET for ch in cleaned):
        return None
    return cleaned


def verify_and_consume_recovery_code(db: Session, *, user_id: str, raw_code: str) -> bool:
    """Verify single-use recovery code via prefix lookup and consume transactionally."""
    cleaned = normalize_recovery_code(raw_code)
    if cleaned is None:
        return False
    prefix = cleaned[:4]
    candidates = (
        db.execute(
            select(RecoveryCode).where(
                RecoveryCode.user_id == user_id,
                RecoveryCode.code_prefix == prefix,
                RecoveryCode.used_at.is_(None),
                RecoveryCode.revoked_at.is_(None),
            )
        )
        .scalars()
        .all()
    )
    now = utc_now_iso()
    for row in candidates:
        if verify_password_sync(row.code_hash, cleaned).valid:
            res = db.execute(
                update(RecoveryCode)
                .where(
                    RecoveryCode.id == row.id,
                    RecoveryCode.used_at.is_(None),
                    RecoveryCode.revoked_at.is_(None),
                )
                .values(used_at=now)
            )
            return res.rowcount == 1
    return False
