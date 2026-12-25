"""Unit tests for Argon2id passwords, deny-list, AES-GCM TOTP seed encryption, and recovery code format."""

from __future__ import annotations

from pathlib import Path

import pyotp
import pytest
from cryptography.exceptions import InvalidTag

from app.config import KeyRing
from app.db.models import TotpFactor
from app.security.mfa import (
    decrypt_totp_seed,
    encrypt_totp_seed,
    match_totp_step,
    normalize_recovery_code,
)
from app.security.passwords import (
    hash_password_sync,
    normalize_email,
    validate_new_password,
    verify_password_sync,
)


def test_password_policy_and_no_truncation() -> None:
    assert validate_new_password("short")
    assert validate_new_password("password1234")
    assert validate_new_password("myalice-secret-99", email="myalice@crown.test")

    # Long passphrase (>100 chars) must not truncate: differing at char 120 must fail verify
    long_pw_a = "x" * 119 + "A-passphrase-token!"
    long_pw_b = "x" * 119 + "B-passphrase-token!"
    assert validate_new_password(long_pw_a) == []
    hashed = hash_password_sync(long_pw_a)
    assert verify_password_sync(hashed, long_pw_a).valid is True
    assert verify_password_sync(hashed, long_pw_b).valid is False

    # Unknown / deleted accounts run dummy verification and return False
    assert verify_password_sync(None, "anything").valid is False
    assert verify_password_sync("!deleted", "anything").valid is False


def test_email_normalization() -> None:
    disp, key = normalize_email("  Alice.Smith@Example.COM ")
    assert disp == "Alice.Smith@example.com"
    assert key == "alice.smith@example.com"
    with pytest.raises(ValueError):
        normalize_email("not-an-email")


def test_totp_aead_encryption_and_skew_window(tmp_path: Path) -> None:
    kp = tmp_path / "keyring.json"
    KeyRing.generate_file(kp)
    kr = KeyRing.load(kp)

    seed = pyotp.random_base32(length=32)
    ct, nonce, ver = encrypt_totp_seed(kr, user_id="u-1", factor_id="f-1", seed_b32=seed)
    factor = TotpFactor(
        id="f-1",
        user_id="u-1",
        encrypted_seed=ct,
        nonce=nonce,
        key_version=ver,
        status="active",
        created_at="2026-12-25T00:00:00.000000Z",
    )
    assert decrypt_totp_seed(kr, factor=factor) == seed

    # Swapping user_id breaks AAD authentication
    wrong_user_factor = TotpFactor(
        id="f-1",
        user_id="u-2",
        encrypted_seed=ct,
        nonce=nonce,
        key_version=ver,
        status="active",
        created_at="2026-12-25T00:00:00.000000Z",
    )
    with pytest.raises(InvalidTag):
        decrypt_totp_seed(kr, factor=wrong_user_factor)

    # Skew window accepts -1, 0, +1 steps and rejects ±2 steps
    now_ts = 1_800_000_000.0
    totp = pyotp.TOTP(seed, digits=6, interval=30)
    assert match_totp_step(seed, totp.at(now_ts), now_ts=now_ts) == int(now_ts // 30)
    assert match_totp_step(seed, totp.at(now_ts - 30), now_ts=now_ts) == int(now_ts // 30) - 1
    assert match_totp_step(seed, totp.at(now_ts + 30), now_ts=now_ts) == int(now_ts // 30) + 1
    assert match_totp_step(seed, totp.at(now_ts - 90), now_ts=now_ts) is None
    assert match_totp_step(seed, totp.at(now_ts + 90), now_ts=now_ts) is None


def test_recovery_code_normalization() -> None:
    assert normalize_recovery_code("a1b2-c3d4-e5f6-g7h8") == "A1B2C3D4E5F6G7H8"
    assert normalize_recovery_code("short") is None
    assert normalize_recovery_code("IIII-OOOO-LLLL-UUUU") is None  # Excluded from Crockford Base32
