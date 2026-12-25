"""Shared pytest fixtures for CrownCloud Stage 5 backend test suite (real on-disk SQLite + NTFS temp dirs)."""

from __future__ import annotations

import hashlib
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from app.cli import cmd_bootstrap_admin, cmd_init_store
from app.config import Settings
from app.main import create_app

TEST_ORIGIN = "https://drive.crown.test"
TEST_API_BASE = "https://api.crown.test"
ADMIN_EMAIL = "admin@crown.test"
ADMIN_PASSWORD = "velvet-harbor-quartz-7429"


def make_fake_scanner(tmp_path: Path) -> Path:
    """Create a real deterministic local scanner executable (.cmd -> python) for fail-closed tests."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    py_script = tmp_path / "fake_scanner_impl.py"
    py_script.write_text(
        """
import sys, time
from pathlib import Path
data = Path(sys.argv[1]).read_bytes()
if b"EICAR-MALWARE-MARKER" in data:
    sys.exit(2)
if b"SCANNER-ERROR-MARKER" in data:
    sys.exit(99)
if b"SCANNER-TIMEOUT-MARKER" in data:
    time.sleep(5)
    sys.exit(0)
sys.exit(0)
""".strip(),
        encoding="utf-8",
    )
    if sys.platform == "win32":
        wrapper = tmp_path / "fake_scanner.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{py_script}" %1\r\n', encoding="ascii")
        return wrapper
    wrapper = tmp_path / "fake_scanner.sh"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py_script}" "$1"\n', encoding="ascii")
    wrapper.chmod(0o755)
    return wrapper


def make_test_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """Build isolated test Settings ignoring any developer .env file."""
    scanner = make_fake_scanner(tmp_path)
    defaults: dict[str, Any] = {
        "CC_ENV": "test",
        "CC_UI_ORIGIN": TEST_ORIGIN,
        "CC_API_HOST": "api.crown.test",
        "CC_BIND_HOST": "127.0.0.1",
        "CC_PORT": 8765,
        "CC_STORAGE_ROOT": str(tmp_path / "store"),
        "CC_KEY_FILE": str(tmp_path / "config" / "keyring.json"),
        "CC_LOG_DIR": str(tmp_path / "logs"),
        "CC_BACKUP_ROOT": str(tmp_path / "backups"),
        "CC_CHUNK_BYTES": 1_048_576,  # 1 MiB for fast boundary tests
        "CC_MAX_FILE_BYTES": 16 * 1024 * 1024,
        "CC_MIN_FREE_BYTES": 1024 * 1024,
        "CC_MAX_CONCURRENT_UPLOADS_PER_USER": 4,
        "CC_UPLOAD_TTL_SECONDS": 3600,
        "CC_SESSION_IDLE_SECONDS": 600,
        "CC_SESSION_MAX_SECONDS": 3600,
        "CC_REAUTH_WINDOW_SECONDS": 300,
        "CC_SCANNER_KIND": "command",
        "CC_SCANNER_PATH": str(scanner),
        "CC_SCAN_TIMEOUT_SECONDS": 2,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


@pytest.fixture()
def store_settings(tmp_path: Path) -> Settings:
    settings = make_test_settings(tmp_path)
    assert cmd_init_store(settings) == 0
    with patch("getpass.getpass", side_effect=[ADMIN_PASSWORD, ADMIN_PASSWORD]):
        assert cmd_bootstrap_admin(settings, email_arg=ADMIN_EMAIL) == 0
    return settings


@pytest.fixture()
async def app_env(store_settings: Settings) -> AsyncIterator[tuple[Any, Settings]]:
    app = create_app(store_settings)
    async with app.router.lifespan_context(app):
        yield app, store_settings


async def make_client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=TEST_API_BASE,
    )


async def login_and_get_csrf(
    client: httpx.AsyncClient,
    email: str,
    password: str,
    *,
    origin: str = TEST_ORIGIN,
) -> tuple[httpx.Response, str | None]:
    resp = await client.post(
        "/api/v1/auth/login",
        headers={"Origin": origin, "Content-Type": "application/json"},
        json={"email": email, "password": password},
    )
    csrf = resp.json().get("csrf_token") if resp.status_code == 200 else None
    return resp, csrf


def mut_headers(csrf: str, *, origin: str = TEST_ORIGIN, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"Origin": origin, "X-CSRF-Token": csrf}
    if extra:
        h.update(extra)
    return h


async def create_user_via_admin(
    admin_client: httpx.AsyncClient,
    admin_csrf: str,
    *,
    email: str,
    temp_password: str,
    final_password: str,
    role: str = "user",
    capability_mask: str = "RW",
    quota_bytes: int | None = None,
    app: Any,
) -> tuple[dict[str, Any], httpx.AsyncClient, str]:
    """Create account via admin API, complete mandatory first-login password change, and return (user, client, csrf)."""
    r_create = await admin_client.post(
        "/api/v1/users",
        headers=mut_headers(admin_csrf),
        json={
            "email": email,
            "temporary_password": temp_password,
            "role": role,
            "capability_mask": capability_mask,
            "quota_bytes": quota_bytes,
        },
    )
    assert r_create.status_code == 201, r_create.text
    user_rec = r_create.json()

    user_client = await make_client(app)
    r_login, ch_csrf = await login_and_get_csrf(user_client, email, temp_password)
    assert r_login.status_code == 200 and r_login.json()["next_step"] == "password_change", r_login.text
    assert ch_csrf is not None

    r_cp = await user_client.post(
        "/api/v1/auth/change-password",
        headers=mut_headers(ch_csrf),
        json={"new_password": final_password},
    )
    assert r_cp.status_code == 200 and r_cp.json()["status"] == "authenticated", r_cp.text
    return user_rec, user_client, r_cp.json()["csrf_token"]


async def upload_bytes_e2e(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    parent_id: str,
    name: str,
    payload: bytes,
    chunk_size: int = 1_048_576,
) -> dict[str, Any]:
    """Perform full POST /uploads -> sequential PUT /parts -> POST /complete -> poll GET /uploads/{id}."""
    full_sha = hashlib.sha256(payload).hexdigest()
    r_init = await client.post(
        "/api/v1/uploads",
        headers=mut_headers(csrf, extra={"Idempotency-Key": str(uuid.uuid4())}),
        json={
            "parent_id": parent_id,
            "name": name,
            "declared_size": len(payload),
            "client_sha256": full_sha,
        },
    )
    assert r_init.status_code == 201, r_init.text
    up = r_init.json()
    up_id = up["id"]

    offset = 0
    while offset < len(payload):
        chunk = payload[offset : offset + chunk_size]
        part_sha = hashlib.sha256(chunk).hexdigest()
        r_part = await client.put(
            f"/api/v1/uploads/{up_id}/parts/{offset}",
            headers=mut_headers(csrf, extra={"Content-Type": "application/octet-stream", "X-Part-SHA256": part_sha}),
            content=chunk,
        )
        assert r_part.status_code == 200, r_part.text
        offset += len(chunk)

    r_comp = await client.post(f"/api/v1/uploads/{up_id}/complete", headers=mut_headers(csrf))
    assert r_comp.status_code == 202, r_comp.text

    r_status = await client.get(f"/api/v1/uploads/{up_id}")
    assert r_status.status_code == 200, r_status.text
    return r_status.json()
