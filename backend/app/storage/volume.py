"""Local NTFS volume identity, sentinel verification, and reparse-point safety checks."""

from __future__ import annotations

import ctypes
import json
import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings

FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class VolumeHealth:
    state_ok: bool
    objects_ok: bool
    volume_guid: str | None
    filesystem: str | None
    reason: str | None = None


def is_reparse_point(path: Path) -> bool:
    """Return True if path (or any existing symlink/junction) is a Windows reparse point or POSIX symlink."""
    if path.is_symlink():
        return True
    if sys.platform == "win32" and path.exists():
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs != INVALID_FILE_ATTRIBUTES and (attrs & FILE_ATTRIBUTE_REPARSE_POINT):
            return True
    return False


def get_windows_volume_info(path: Path) -> tuple[str | None, str | None]:
    """Return (volume_guid, filesystem_name) on Windows via Win32 kernel32 APIs (no CIM/WMI required)."""
    if sys.platform != "win32":
        return None, None
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    k32 = ctypes.windll.kernel32
    mount_buf = ctypes.create_unicode_buffer(261)
    if not k32.GetVolumePathNameW(str(probe), mount_buf, len(mount_buf)):
        return None, None
    mount_point = mount_buf.value

    guid_buf = ctypes.create_unicode_buffer(128)
    guid: str | None = None
    if k32.GetVolumeNameForVolumeMountPointW(mount_point, guid_buf, len(guid_buf)):
        guid = guid_buf.value

    fs_buf = ctypes.create_unicode_buffer(64)
    fs_name: str | None = None
    if k32.GetVolumeInformationW(mount_point, None, 0, None, None, None, fs_buf, len(fs_buf)):
        fs_name = fs_buf.value
    return guid, fs_name


def assert_no_reparse_ancestors(target: Path, stop_at: Path) -> None:
    """Verify neither target nor intermediate directories up to stop_at are reparse points/symlinks."""
    cur = target
    stop_resolved = os.path.normcase(str(stop_at))
    while True:
        if cur.exists() and is_reparse_point(cur):
            raise PermissionError(f"Reparse point or symlink rejected: {cur}")
        if os.path.normcase(str(cur)) == stop_resolved or cur.parent == cur:
            break
        cur = cur.parent


def write_sentinel_files(settings: Settings, store_uuid: str, volume_guid: str) -> None:
    """Write matching store sentinels during explicit offline initialization."""
    payload = {"store_uuid": store_uuid, "volume_guid": volume_guid, "schema_version": 1}
    for target in (settings.sentinel_path, settings.objects_sentinel_path):
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)


def read_sentinel_uuid(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        val = data.get("store_uuid")
        return str(val) if isinstance(val, str) and val else None
    except Exception:
        return None


def check_directory_writable(directory: Path) -> bool:
    if not directory.is_dir() or is_reparse_point(directory):
        return False
    probe = directory / f".cc-write-probe-{os.getpid()}-{uuid.uuid4().hex}"
    try:
        with open(probe, "wb") as fh:
            fh.write(b"ok")
            fh.flush()
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        probe.unlink(missing_ok=True)
        return False


def check_volume_health(
    settings: Settings,
    expected_store_uuid: str | None,
    *,
    check_objects: bool = True,
) -> VolumeHealth:
    """Inspect storage root, NTFS identity, reparse points, and independent state/objects sentinels.

    Never initializes a missing store; fails closed when state or objects disappear.
    """
    root = settings.cc_storage_root
    if not root.is_dir():
        return VolumeHealth(False, False, None, None, "storage_root_missing")
    if is_reparse_point(root):
        return VolumeHealth(False, False, None, None, "storage_root_reparse_point")

    vol_guid, fs_name = get_windows_volume_info(root)
    if sys.platform == "win32" and fs_name and fs_name.upper() != "NTFS":
        return VolumeHealth(False, False, vol_guid, fs_name, "non_ntfs_volume")
    if settings.cc_volume_guid and vol_guid and vol_guid.lower() != settings.cc_volume_guid.lower():
        return VolumeHealth(False, False, vol_guid, fs_name, "volume_guid_mismatch")

    # State DB availability
    if not settings.db_path.is_file() or is_reparse_point(settings.state_dir) or is_reparse_point(settings.db_path):
        return VolumeHealth(False, False, vol_guid, fs_name, "state_db_missing")
    state_uuid = read_sentinel_uuid(settings.sentinel_path)
    if not state_uuid or (expected_store_uuid and state_uuid != expected_store_uuid):
        return VolumeHealth(False, False, vol_guid, fs_name, "state_sentinel_mismatch")

    # Objects & staging availability (independent of state DB so status endpoint can still report 503 storage_unavailable)
    if not check_objects:
        return VolumeHealth(state_ok=True, objects_ok=True, volume_guid=vol_guid, filesystem=fs_name, reason=None)

    objects_ok = True
    reason: str | None = None
    if (
        not settings.objects_dir.is_dir()
        or not settings.staging_dir.is_dir()
        or is_reparse_point(settings.objects_dir)
        or is_reparse_point(settings.staging_dir)
    ):
        objects_ok = False
        reason = "objects_dir_missing"
    else:
        obj_uuid = read_sentinel_uuid(settings.objects_sentinel_path)
        if not obj_uuid or obj_uuid != state_uuid:
            objects_ok = False
            reason = "objects_sentinel_mismatch"
        elif not check_directory_writable(settings.staging_dir):
            objects_ok = False
            reason = "staging_not_writable"

    return VolumeHealth(
        state_ok=True,
        objects_ok=objects_ok,
        volume_guid=vol_guid,
        filesystem=fs_name,
        reason=reason,
    )


def derive_object_path(objects_dir: Path, object_id: str) -> Path:
    """Derive immutable sharded object path strictly from UUIDv4 object_id (zero user components)."""
    cleaned = object_id.replace("-", "").lower()
    if len(cleaned) != 32 or any(c not in "0123456789abcdef" for c in cleaned):
        raise ValueError("Invalid opaque object_id")
    return objects_dir / cleaned[0:2] / cleaned[2:4] / object_id
