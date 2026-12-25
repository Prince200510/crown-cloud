"""Pydantic Settings configuration and versioned key-ring loader for CrownCloud."""

from __future__ import annotations

import base64
import json
import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PLACEHOLDER_HOSTS = {"example.com", "drive.example.com", "api.example.com"}
LOOPBACK_HOSTS = {"127.0.0.1", "::1"}


@dataclass(frozen=True, slots=True)
class KeyMaterial:
    version: int
    aead_key: bytes
    csrf_key: bytes


class KeyRing:
    """In-memory versioned key ring loaded from CC_KEY_FILE. Never logged or serialized to responses."""

    def __init__(self, active_version: int, keys: dict[int, KeyMaterial]) -> None:
        if active_version not in keys:
            raise ValueError(f"active_version {active_version} missing from key ring")
        self._active_version = active_version
        self._keys = keys

    @property
    def active_version(self) -> int:
        return self._active_version

    @property
    def active(self) -> KeyMaterial:
        return self._keys[self._active_version]

    def get(self, version: int) -> KeyMaterial:
        if version not in self._keys:
            raise KeyError(f"Unknown key version: {version}")
        return self._keys[version]

    @property
    def versions(self) -> list[int]:
        return sorted(self._keys.keys())

    @classmethod
    def load(cls, path: Path) -> KeyRing:
        if not path.is_file():
            raise FileNotFoundError(f"Key file does not exist: {path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        active_version = int(raw["active_version"])
        parsed: dict[int, KeyMaterial] = {}
        for ver_str, entry in raw["keys"].items():
            ver = int(ver_str)
            aead = base64.b64decode(entry["aead_key_b64"])
            csrf = base64.b64decode(entry["csrf_key_b64"])
            if len(aead) != 32 or len(csrf) != 32:
                raise ValueError(f"Key version {ver} must contain 32-byte keys")
            parsed[ver] = KeyMaterial(version=ver, aead_key=aead, csrf_key=csrf)
        return cls(active_version=active_version, keys=parsed)

    @staticmethod
    def generate_file(path: Path, *, overwrite: bool = False) -> int:
        if path.exists() and not overwrite:
            raise FileExistsError(f"Key file already exists: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "active_version": 1,
            "keys": {
                "1": {
                    "aead_key_b64": base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
                    "csrf_key_b64": base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
                }
            },
        }
        flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if overwrite else os.O_EXCL)
        fd = os.open(str(path), flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            if not overwrite and path.exists():
                path.unlink(missing_ok=True)
            raise
        return 1


def _reject_unc_path(value: Path, field_name: str) -> Path:
    raw = str(value)
    if raw.startswith("\\\\") and not raw.startswith("\\\\?\\Volume{"):
        raise ValueError(f"{field_name} must be a local path, never an SMB/UNC share")
    if not value.is_absolute():
        raise ValueError(f"{field_name} must be an absolute path")
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=os.environ.get("CC_ENV_FILE", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    cc_env: Literal["development", "test", "production"] = Field(default="development", alias="CC_ENV")
    cc_ui_origin: str = Field(default="https://localhost:5173", alias="CC_UI_ORIGIN")
    cc_api_host: str = Field(default="127.0.0.1:8765", alias="CC_API_HOST")
    cc_bind_host: str = Field(default="127.0.0.1", alias="CC_BIND_HOST")
    cc_port: int = Field(default=8765, ge=1024, le=65535, alias="CC_PORT")

    cc_volume_guid: str | None = Field(default=None, alias="CC_VOLUME_GUID")
    cc_storage_root: Path = Field(alias="CC_STORAGE_ROOT")
    cc_local_drive_root: Path | None = Field(default=None, alias="CC_LOCAL_DRIVE_ROOT")
    cc_db_path: Path | None = Field(default=None, alias="CC_DB_PATH")
    cc_key_file: Path = Field(alias="CC_KEY_FILE")
    cc_log_dir: Path = Field(alias="CC_LOG_DIR")

    cc_chunk_bytes: int = Field(default=8_388_608, ge=1_048_576, le=67_108_864, alias="CC_CHUNK_BYTES")
    cc_max_file_bytes: int = Field(default=10_737_418_240, ge=0, alias="CC_MAX_FILE_BYTES")
    cc_min_free_bytes: int = Field(default=10_737_418_240, ge=0, alias="CC_MIN_FREE_BYTES")
    cc_max_concurrent_uploads_per_user: int = Field(
        default=4, ge=1, le=16, alias="CC_MAX_CONCURRENT_UPLOADS_PER_USER"
    )
    cc_upload_ttl_seconds: int = Field(default=86400, ge=60, le=604800, alias="CC_UPLOAD_TTL_SECONDS")

    cc_session_idle_seconds: int = Field(default=1800, ge=1, le=86400, alias="CC_SESSION_IDLE_SECONDS")
    cc_session_max_seconds: int = Field(default=43200, ge=1, le=604800, alias="CC_SESSION_MAX_SECONDS")
    cc_reauth_window_seconds: int = Field(default=300, ge=1, le=900, alias="CC_REAUTH_WINDOW_SECONDS")
    cc_trusted_proxy_ips: str = Field(default="127.0.0.1,::1", alias="CC_TRUSTED_PROXY_IPS")

    cc_scanner_path: Path | None = Field(default=None, alias="CC_SCANNER_PATH")
    cc_scanner_kind: Literal["auto", "defender", "clamav", "command", "disabled_for_dev"] = Field(
        default="auto", alias="CC_SCANNER_KIND"
    )
    cc_scan_timeout_seconds: int = Field(default=120, ge=1, le=1800, alias="CC_SCAN_TIMEOUT_SECONDS")

    cc_tunnel_metrics_url: str | None = Field(default=None, alias="CC_TUNNEL_METRICS_URL")
    cc_backup_root: Path | None = Field(default=None, alias="CC_BACKUP_ROOT")
    cc_backup_volume_guid: str | None = Field(default=None, alias="CC_BACKUP_VOLUME_GUID")

    @field_validator(
        "cc_volume_guid",
        "cc_tunnel_metrics_url",
        "cc_backup_volume_guid",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("cc_db_path", "cc_scanner_path", "cc_backup_root", "cc_local_drive_root", mode="before")
    @classmethod
    def _empty_path_to_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("cc_ui_origin")
    @classmethod
    def _validate_origin(cls, v: str) -> str:
        origin = v.strip()
        if not origin or "*" in origin or origin.endswith("/"):
            raise ValueError("CC_UI_ORIGIN must be an exact origin without wildcards or trailing slash")
        parsed = urlparse(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path or parsed.query:
            raise ValueError("CC_UI_ORIGIN must contain only scheme and host[:port]")
        return origin

    @field_validator("cc_tunnel_metrics_url")
    @classmethod
    def _validate_tunnel_metrics(cls, v: str | None) -> str | None:
        if v is None:
            return None
        parsed = urlparse(v)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in LOOPBACK_HOSTS:
            raise ValueError("CC_TUNNEL_METRICS_URL must target loopback (127.0.0.1 or ::1) only")
        return v

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> Settings:
        _reject_unc_path(self.cc_storage_root, "CC_STORAGE_ROOT")
        _reject_unc_path(self.cc_key_file, "CC_KEY_FILE")
        _reject_unc_path(self.cc_log_dir, "CC_LOG_DIR")
        if self.cc_db_path is not None:
            _reject_unc_path(self.cc_db_path, "CC_DB_PATH")
        if self.cc_local_drive_root is not None:
            _reject_unc_path(self.cc_local_drive_root, "CC_LOCAL_DRIVE_ROOT")
        if self.cc_backup_root is not None:
            _reject_unc_path(self.cc_backup_root, "CC_BACKUP_ROOT")

        if self.cc_max_file_bytes < self.cc_chunk_bytes and self.cc_env != "test":
            raise ValueError("CC_MAX_FILE_BYTES must be >= CC_CHUNK_BYTES")
        if self.cc_session_max_seconds < self.cc_session_idle_seconds:
            raise ValueError("CC_SESSION_MAX_SECONDS must be >= CC_SESSION_IDLE_SECONDS")
        if self.cc_env != "test":
            if self.cc_session_idle_seconds < 300:
                raise ValueError("CC_SESSION_IDLE_SECONDS must be >= 300 outside test env")
            if self.cc_reauth_window_seconds < 60:
                raise ValueError("CC_REAUTH_WINDOW_SECONDS must be >= 60 outside test env")
            if self.cc_upload_ttl_seconds < 300:
                raise ValueError("CC_UPLOAD_TTL_SECONDS must be >= 300 outside test env")
            if self.cc_scan_timeout_seconds < 10:
                raise ValueError("CC_SCAN_TIMEOUT_SECONDS must be >= 10 outside test env")

        if (
            self.cc_volume_guid
            and self.cc_backup_volume_guid
            and self.cc_volume_guid.lower() == self.cc_backup_volume_guid.lower()
        ):
            raise ValueError("CC_BACKUP_VOLUME_GUID must differ from CC_VOLUME_GUID")

        if self.cc_env == "production":
            if self.cc_bind_host not in LOOPBACK_HOSTS:
                raise ValueError("Production CC_BIND_HOST must be loopback (127.0.0.1 or ::1)")
            ui_parsed = urlparse(self.cc_ui_origin)
            ui_host = (ui_parsed.hostname or "").lower()
            api_host = self.cc_api_host.split(":")[0].lower()
            if ui_parsed.scheme != "https":
                raise ValueError("Production CC_UI_ORIGIN must use https")
            if ui_host in PLACEHOLDER_HOSTS or ui_host.endswith(".example.com") or ui_host.endswith(".vercel.app"):
                raise ValueError("Production CC_UI_ORIGIN rejects placeholder and *.vercel.app preview domains")
            if ui_host in {"localhost", "127.0.0.1", "::1"}:
                raise ValueError("Production CC_UI_ORIGIN cannot be localhost")
            if api_host in PLACEHOLDER_HOSTS or api_host.endswith(".example.com"):
                raise ValueError("Production CC_API_HOST rejects placeholder domains")
            if not self.cc_volume_guid:
                raise ValueError("Production requires explicit CC_VOLUME_GUID")
            if self.cc_scanner_kind == "disabled_for_dev" or self.cc_scanner_path is None:
                raise ValueError("Production requires a configured local offline malware scanner")
            if self.cc_min_free_bytes < 1_073_741_824:
                raise ValueError("Production CC_MIN_FREE_BYTES must be at least 1 GiB")

        return self

    @property
    def state_dir(self) -> Path:
        return self.cc_storage_root / "state"

    @property
    def db_path(self) -> Path:
        return self.cc_db_path if self.cc_db_path is not None else (self.state_dir / "crowncloud.db")

    @property
    def staging_dir(self) -> Path:
        return self.cc_storage_root / "staging"

    @property
    def quarantine_dir(self) -> Path:
        return self.staging_dir / "quarantine"

    @property
    def objects_dir(self) -> Path:
        return self.cc_storage_root / "objects"

    @property
    def local_trash_dir(self) -> Path:
        return self.cc_storage_root / "local-trash"

    @property
    def local_uploads_dir(self) -> Path:
        return self.staging_dir / "local-uploads"

    @property
    def is_local_drive_mode(self) -> bool:
        return self.cc_local_drive_root is not None

    @property
    def sentinel_path(self) -> Path:
        return self.state_dir / "sentinel.json"

    @property
    def objects_sentinel_path(self) -> Path:
        return self.objects_dir / ".crowncloud-objects-sentinel"

    @property
    def trusted_proxy_ips(self) -> frozenset[str]:
        return frozenset(ip.strip() for ip in self.cc_trusted_proxy_ips.split(",") if ip.strip())

    @property
    def cookie_secure(self) -> bool:
        return self.cc_env == "production" or urlparse(self.cc_ui_origin).scheme == "https"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
