"""Unit tests for configuration guards, key ring, SQLite >=3.51.3 check, and NTFS volume helpers."""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.config import KeyRing, Settings
from app.db.engine import assert_sqlite_version
from app.storage.volume import derive_object_path


def test_sqlite_runtime_meets_wal_reset_floor() -> None:
    ver = assert_sqlite_version()
    assert ver >= (3, 51, 3)

    with patch.object(sqlite3, "sqlite_version_info", (3, 50, 4)):
        with pytest.raises(RuntimeError, match="3.51.3"):
            assert_sqlite_version()


def test_production_settings_reject_placeholders_and_unsafe_defaults(tmp_path: Path) -> None:
    valid = dict(
        CC_ENV="production",
        CC_UI_ORIGIN="https://drive.homecloud.org",
        CC_API_HOST="api.homecloud.org",
        CC_BIND_HOST="127.0.0.1",
        CC_PORT=8765,
        CC_VOLUME_GUID=r"\\?\Volume{11111111-2222-3333-4444-555555555555}\\",
        CC_STORAGE_ROOT=str(tmp_path / "store"),
        CC_KEY_FILE=str(tmp_path / "cfg" / "keyring.json"),
        CC_LOG_DIR=str(tmp_path / "logs"),
        CC_SCANNER_PATH=str(tmp_path / "MpCmdRun.exe"),
        CC_SCANNER_KIND="defender",
        CC_MIN_FREE_BYTES=2 * 1024 * 1024 * 1024,
    )
    cfg = Settings(_env_file=None, **valid)
    assert cfg.cookie_secure is True

    invalid_overrides = [
        {"CC_UI_ORIGIN": "https://drive.example.com"},
        {"CC_UI_ORIGIN": "https://crown-git-main.vercel.app"},
        {"CC_UI_ORIGIN": "http://drive.homecloud.org"},
        {"CC_UI_ORIGIN": "https://*.homecloud.org"},
        {"CC_UI_ORIGIN": "https://drive.homecloud.org/"},
        {"CC_API_HOST": "api.example.com"},
        {"CC_BIND_HOST": "0.0.0.0"},
        {"CC_VOLUME_GUID": None},
        {"CC_SCANNER_KIND": "disabled_for_dev"},
        {"CC_SCANNER_PATH": None},
        {"CC_MIN_FREE_BYTES": 100},
        {"CC_BACKUP_VOLUME_GUID": valid["CC_VOLUME_GUID"]},
        {"CC_TUNNEL_METRICS_URL": "http://192.168.1.10:20241/ready"},
        {"CC_STORAGE_ROOT": r"\\fileserver\share\crowncloud"},
    ]
    for ov in invalid_overrides:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **{**valid, **ov})


def test_keyring_generate_load_and_no_overwrite(tmp_path: Path) -> None:
    kp = tmp_path / "sec" / "keyring.json"
    ver = KeyRing.generate_file(kp)
    assert ver == 1
    with pytest.raises(FileExistsError):
        KeyRing.generate_file(kp)

    kr = KeyRing.load(kp)
    assert kr.active_version == 1
    assert len(kr.active.aead_key) == 32
    assert len(kr.active.csrf_key) == 32
    assert kr.active.aead_key != kr.active.csrf_key


def test_derive_object_path_sharding_and_validation(tmp_path: Path) -> None:
    oid = str(uuid.uuid4())
    cleaned = oid.replace("-", "")
    p = derive_object_path(tmp_path, oid)
    assert p == tmp_path / cleaned[0:2] / cleaned[2:4] / oid

    for bad in ("../escape", "not-a-uuid", "a/b/c", "CON"):
        with pytest.raises(ValueError):
            derive_object_path(tmp_path, bad)
