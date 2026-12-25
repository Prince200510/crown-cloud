"""Argon2id password hashing, bounded concurrency, dummy timing verification, and local deny-list."""

from __future__ import annotations

import asyncio
import threading
import unicodedata
from dataclasses import dataclass

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Baseline Argon2id parameters: 64 MiB, time cost 3, parallelism 1
_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=1,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Bound concurrent Argon2id hashes to prevent memory/CPU exhaustion
_THREAD_SEMAPHORE = threading.BoundedSemaphore(2)
_ASYNC_SEMAPHORE: asyncio.Semaphore | None = None
_DUMMY_HASH: str | None = None

# Built-in local compromised / common password deny-list (normalized lowercase)
_COMMON_PASSWORDS: frozenset[str] = frozenset(
    {
        "password",
        "password123",
        "password1234",
        "password12345",
        "123456789012",
        "1234567890123",
        "qwerty123456",
        "letmein12345",
        "welcome12345",
        "admin1234567",
        "administrator",
        "crowncloud123",
        "crowncloud2026",
        "changeme1234",
        "iloveyou1234",
        "correcthorsebatterystaple",
        "correct-horse-battery-staple",
        "aaaaaaaaaaaa",
        "000000000000",
        "111111111111",
        "passw0rd1234",
        "qwertyuiop12",
        "trustno12345",
    }
)


def _get_dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = _HASHER.hash("crowncloud-dummy-verification-secret-never-matches")
    return _DUMMY_HASH


def _get_async_semaphore() -> asyncio.Semaphore:
    global _ASYNC_SEMAPHORE
    if _ASYNC_SEMAPHORE is None:
        _ASYNC_SEMAPHORE = asyncio.Semaphore(2)
    return _ASYNC_SEMAPHORE


def normalize_email(raw: str) -> tuple[str, str]:
    """Return (canonical_display_email, email_key) using NFC + casefold normalization."""
    cleaned = unicodedata.normalize("NFC", raw.strip())
    if "@" not in cleaned or len(cleaned) < 3 or len(cleaned) > 320:
        raise ValueError("Invalid email format")
    local, _, domain = cleaned.rpartition("@")
    if not local or not domain or "." not in domain or any(ch.isspace() for ch in cleaned):
        raise ValueError("Invalid email format")
    display = f"{local}@{domain.lower()}"
    return display, display.casefold()


def validate_new_password(password: str, *, email: str | None = None) -> list[str]:
    """Validate passphrase strength locally without truncating; returns list of error messages."""
    errors: list[str] = []
    if len(password) < 12:
        errors.append("Password must be at least 12 characters long.")
    if len(password) > 1024:
        errors.append("Password must not exceed 1024 characters.")
    if "\x00" in password:
        errors.append("Password cannot contain NUL characters.")

    folded = unicodedata.normalize("NFC", password).strip().casefold()
    compact = "".join(ch for ch in folded if ch.isalnum())
    if folded in _COMMON_PASSWORDS or compact in _COMMON_PASSWORDS:
        errors.append("Password is too common or known compromised; choose a unique passphrase.")
    if len(set(password)) < 4:
        errors.append("Password must use at least 4 distinct characters.")
    if email:
        local_part = email.split("@", 1)[0].strip().casefold()
        if len(local_part) >= 4 and local_part in folded:
            errors.append("Password must not contain your email address.")
    return errors


def hash_password_sync(password: str) -> str:
    with _THREAD_SEMAPHORE:
        return _HASHER.hash(password)


@dataclass(frozen=True, slots=True)
class VerifyResult:
    valid: bool
    needs_rehash: bool


def verify_password_sync(stored_hash: str | None, candidate: str) -> VerifyResult:
    """Verify candidate against stored_hash, or run a dummy Argon2id hash if stored_hash is absent/deleted."""
    with _THREAD_SEMAPHORE:
        if not stored_hash or stored_hash == "!deleted" or not stored_hash.startswith("$argon2"):
            try:
                _HASHER.verify(_get_dummy_hash(), candidate)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                pass
            return VerifyResult(valid=False, needs_rehash=False)
        try:
            _HASHER.verify(stored_hash, candidate)
            return VerifyResult(valid=True, needs_rehash=_HASHER.check_needs_rehash(stored_hash))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return VerifyResult(valid=False, needs_rehash=False)


async def hash_password(password: str) -> str:
    async with _get_async_semaphore():
        return await asyncio.to_thread(hash_password_sync, password)


async def verify_password(stored_hash: str | None, candidate: str) -> VerifyResult:
    async with _get_async_semaphore():
        return await asyncio.to_thread(verify_password_sync, stored_hash, candidate)
