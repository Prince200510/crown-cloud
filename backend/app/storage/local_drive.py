"""Live local-filesystem drive provider (when CC_LOCAL_DRIVE_ROOT is configured).

Exposes an existing local drive/folder (e.g. D:\\) directly through CrownCloud's
REST API so existing files are visible immediately and uploads/folders appear as
plain readable files and folders in Windows File Explorer.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import mimetypes
import os
import re
import shutil
import stat
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psutil

from app.api.errors import ProblemError
from app.api.schemas.models import (
    BreadcrumbItem,
    CreateFolderResponse,
    NodeSummary,
    RootEntry,
    TrashItem,
    UploadStatusResponse,
)
from app.config import Settings
from app.db.models import User, format_utc_iso, utc_now_iso
from app.db.repositories import decode_cursor, encode_cursor
from app.security.policy import MASK_R, MASK_RW, MASK_W
from app.storage.integrity import (
    STREAM_BUFFER_BYTES,
    sniff_mime_type,
    stream_file_sha256_and_size,
)
from app.storage.names import validate_and_normalize_name
from app.storage.scanner import scan_file
from app.storage.transfers import ACTIVE_UPLOAD_STATUSES, UploadLockManager

LOCAL_ROOT_ID = "local:root"
LOCAL_ID_PREFIX = "local:"

_EXCLUDED_TOP_LEVEL: frozenset[str] = frozenset(
    {
        "$recycle.bin",
        "system volume information",
        "recovery",
        "crown-cloud",
        "dumpstack.log",
        "dumpstack.log.tmp",
        "boottel.dat",
        "pagefile.sys",
        "hiberfil.sys",
        "swapfile.sys",
        "msdos.sys",
        "io.sys",
        "config.msi",
        "perflogs",
    }
)
_FOUND_DIR_RE = re.compile(r"^found\.\d+$", re.IGNORECASE)
_WIN_FILE_ATTR_SYSTEM = 0x4


def _drive_root(settings: Settings) -> Path:
    if settings.cc_local_drive_root is None:
        raise ProblemError(503, "service_unavailable", "Local drive mode is not enabled.")
    return settings.cc_local_drive_root.resolve()


def _drive_label(root: Path) -> str:
    raw = str(root).rstrip("\\/")
    if len(raw) == 2 and raw[1] == ":":
        return f"Drive {raw}"
    return root.name or raw


def _excluded_top_names(settings: Settings, root: Path) -> set[str]:
    names = set(_EXCLUDED_TOP_LEVEL)
    # Never expose CrownCloud's own storage/config/app folder if inside the drive root
    for protected in (settings.cc_storage_root, settings.cc_key_file, settings.cc_log_dir):
        try:
            rel = protected.resolve().relative_to(root)
            if rel.parts:
                names.add(rel.parts[0].casefold())
        except ValueError:
            pass
    return names


def _is_excluded_top_level(name: str, excluded_names: set[str], entry_path: Path | None = None) -> bool:
    low = name.casefold()
    if low in excluded_names or _FOUND_DIR_RE.match(low):
        return True
    if entry_path is not None:
        try:
            st = os.lstat(entry_path)
            attrs = getattr(st, "st_file_attributes", 0)
            if attrs & _WIN_FILE_ATTR_SYSTEM:
                return True
        except OSError:
            return True
    return False


def encode_local_id(rel_posix: str) -> str:
    cleaned = rel_posix.strip("/")
    if not cleaned:
        return LOCAL_ROOT_ID
    token = base64.urlsafe_b64encode(cleaned.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{LOCAL_ID_PREFIX}{token}"


def decode_local_id(node_id: str, settings: Settings, *, must_exist: bool = True) -> tuple[Path, str]:
    root = _drive_root(settings)
    if node_id in (LOCAL_ROOT_ID, "root"):
        return root, ""
    if not node_id.startswith(LOCAL_ID_PREFIX):
        raise ProblemError(404, "not_found", "Resource not found.")

    raw_b64 = node_id[len(LOCAL_ID_PREFIX) :]
    if not raw_b64:
        raise ProblemError(404, "not_found", "Resource not found.")
    pad = "=" * ((4 - len(raw_b64) % 4) % 4)
    try:
        rel_posix = base64.urlsafe_b64decode(raw_b64 + pad).decode("utf-8")
    except Exception as exc:
        raise ProblemError(404, "not_found", "Resource not found.") from exc

    if not rel_posix or "\x00" in rel_posix or "\\" in rel_posix or rel_posix.startswith("/"):
        raise ProblemError(404, "not_found", "Resource not found.")

    parts = rel_posix.split("/")
    if any(p in ("", ".", "..") or ":" in p for p in parts):
        raise ProblemError(404, "not_found", "Resource not found.")

    excluded = _excluded_top_names(settings, root)
    if _is_excluded_top_level(parts[0], excluded):
        raise ProblemError(404, "not_found", "Resource not found.")

    candidate = root.joinpath(*parts)
    try:
        if candidate.exists():
            resolved = candidate.resolve()
        else:
            resolved = candidate.parent.resolve() / candidate.name
    except OSError as exc:
        raise ProblemError(404, "not_found", "Resource not found.") from exc

    if not resolved.is_relative_to(root):
        raise ProblemError(404, "not_found", "Resource not found.")
    if must_exist and not candidate.exists():
        raise ProblemError(404, "not_found", "Resource not found.")

    return candidate, "/".join(parts)


def _user_effective_mask_str(user: User) -> str:
    if user.role == "admin":
        return "RW"
    if user.capability_mask == MASK_RW:
        return "RW"
    if user.capability_mask & MASK_R:
        return "R"
    if user.capability_mask & MASK_W:
        return "W"
    return "NONE"


def assert_can_read(user: User) -> None:
    if user.role != "admin" and (user.capability_mask & MASK_R) == 0:
        raise ProblemError(403, "read_required", "Read permission is required.")


def assert_can_write(user: User) -> None:
    if user.role != "admin" and (user.capability_mask & MASK_W) == 0:
        raise ProblemError(403, "permission_denied", "Write permission is required.")


def assert_can_modify(user: User) -> None:
    if user.role != "admin" and user.capability_mask != MASK_RW:
        raise ProblemError(403, "permission_denied", "Read-write permission is required.")


def _stat_to_iso(ts: float) -> str:
    try:
        return format_utc_iso(datetime.fromtimestamp(ts, tz=UTC))
    except (OSError, OverflowError, ValueError):
        return utc_now_iso()


def _stat_revision(st: os.stat_result) -> int:
    return max(1, int(st.st_mtime_ns // 1_000_000))


def _guess_mime(name: str) -> str:
    guessed, _ = mimetypes.guess_type(name)
    return guessed or "application/octet-stream"


def _entry_to_summary(path: Path, rel_posix: str, st: os.stat_result, eff_mask: str) -> NodeSummary:
    is_dir = stat.S_ISDIR(st.st_mode)
    if not rel_posix:
        parent_id: str | None = None
        name = _drive_label(path)
    else:
        parts = rel_posix.split("/")
        name = parts[-1]
        parent_id = LOCAL_ROOT_ID if len(parts) == 1 else encode_local_id("/".join(parts[:-1]))

    return NodeSummary(
        id=encode_local_id(rel_posix),
        parent_id=parent_id,
        kind="folder" if is_dir else "file",
        name=name,
        revision=_stat_revision(st),
        effective_mask="RW" if eff_mask == "RW" else "R",
        byte_count=None if is_dir else int(st.st_size),
        detected_mime=None if is_dir else _guess_mime(name),
        sha256=None,
        created_at=_stat_to_iso(st.st_ctime),
        modified_at=_stat_to_iso(st.st_mtime),
    )


def get_breadcrumbs(settings: Settings, rel_posix: str) -> list[BreadcrumbItem]:
    root = _drive_root(settings)
    crumbs = [BreadcrumbItem(id=LOCAL_ROOT_ID, name=_drive_label(root))]
    if not rel_posix:
        return crumbs
    acc: list[str] = []
    for part in rel_posix.split("/"):
        acc.append(part)
        crumbs.append(BreadcrumbItem(id=encode_local_id("/".join(acc)), name=part))
    return crumbs


def list_roots(settings: Settings, user: User) -> tuple[list[RootEntry], list[RootEntry]]:
    root = _drive_root(settings)
    eff = _user_effective_mask_str(user)
    if eff == "NONE":
        return [], []
    return (
        [
            RootEntry(
                id=LOCAL_ROOT_ID,
                name=_drive_label(root),
                entry_type="personal",
                effective_mask=eff,  # type: ignore[arg-type]
            )
        ],
        [],
    )


def _sort_summaries(items: list[NodeSummary], sort: str) -> None:
    if sort == "name_asc":
        items.sort(key=lambda n: (0 if n.kind == "folder" else 1, n.name.casefold(), n.id))
    elif sort == "name_desc":
        items.sort(key=lambda n: (0 if n.kind == "folder" else 1, n.name.casefold(), n.id), reverse=True)
    elif sort == "modified_desc":
        items.sort(key=lambda n: (n.modified_at, n.id), reverse=True)
    elif sort == "modified_asc":
        items.sort(key=lambda n: (n.modified_at, n.id))
    elif sort == "size_desc":
        items.sort(key=lambda n: ((n.byte_count if n.byte_count is not None else -1), n.name.casefold()), reverse=True)
    elif sort == "size_asc":
        items.sort(key=lambda n: ((n.byte_count if n.byte_count is not None else -1), n.name.casefold()))


def _paginate(items: list[Any], cursor: str | None, limit: int) -> tuple[list[Any], str | None]:
    start_idx = 0
    if cursor:
        try:
            start_idx = max(0, int(decode_cursor(cursor)["offset"]))
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc
    page = items[start_idx : start_idx + limit]
    has_more = (start_idx + limit) < len(items)
    next_cur = encode_cursor({"offset": start_idx + limit}) if has_more else None
    return page, next_cur


def list_nodes(
    settings: Settings,
    user: User,
    *,
    parent: str | None,
    q: str | None,
    sort: str,
    cursor: str | None,
    limit: int,
) -> tuple[list[BreadcrumbItem], list[NodeSummary], str | None]:
    assert_can_read(user)
    root = _drive_root(settings)
    excluded = _excluded_top_names(settings, root)
    eff = _user_effective_mask_str(user)

    if parent and not q:
        dir_path, rel_posix = decode_local_id(parent, settings, must_exist=True)
        if not dir_path.is_dir():
            raise ProblemError(404, "not_found", "Resource not found.")
        crumbs = get_breadcrumbs(settings, rel_posix)
        items: list[NodeSummary] = []
        try:
            with os.scandir(dir_path) as it:
                for entry in it:
                    try:
                        if not rel_posix and _is_excluded_top_level(entry.name, excluded, Path(entry.path)):
                            continue
                        if entry.is_symlink():
                            target_res = Path(entry.path).resolve()
                            if not target_res.is_relative_to(root):
                                continue
                        st = entry.stat(follow_symlinks=False)
                        child_rel = entry.name if not rel_posix else f"{rel_posix}/{entry.name}"
                        items.append(_entry_to_summary(Path(entry.path), child_rel, st, eff))
                    except OSError:
                        continue
        except PermissionError as exc:
            raise ProblemError(403, "permission_denied", "Access denied to folder on disk.") from exc

        _sort_summaries(items, sort)
        page, next_cur = _paginate(items, cursor, limit)
        return crumbs, page, next_cur

    # Bounded recursive search
    start_path, start_rel = (
        decode_local_id(parent, settings, must_exist=True) if parent else (root, "")
    )
    if not start_path.is_dir():
        raise ProblemError(404, "not_found", "Resource not found.")
    crumbs = get_breadcrumbs(settings, start_rel)
    needle = (q or "").strip().casefold()

    matches: list[NodeSummary] = []
    visited = 0
    max_visited = 30_000
    max_matches = 2_000
    stack: list[tuple[Path, str, int]] = [(start_path, start_rel, 0)]

    while stack and visited < max_visited and len(matches) < max_matches:
        cur_dir, cur_rel, depth = stack.pop()
        if depth > 16:
            continue
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    visited += 1
                    if visited > max_visited:
                        break
                    try:
                        if not cur_rel and _is_excluded_top_level(entry.name, excluded, Path(entry.path)):
                            continue
                        if entry.is_symlink():
                            continue
                        st = entry.stat(follow_symlinks=False)
                        child_rel = entry.name if not cur_rel else f"{cur_rel}/{entry.name}"
                        if needle in entry.name.casefold():
                            matches.append(_entry_to_summary(Path(entry.path), child_rel, st, eff))
                            if len(matches) >= max_matches:
                                break
                        if stat.S_ISDIR(st.st_mode):
                            stack.append((Path(entry.path), child_rel, depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue

    _sort_summaries(matches, sort)
    page, next_cur = _paginate(matches, cursor, limit)
    return crumbs, page, next_cur


def get_node_detail(settings: Settings, user: User, node_id: str) -> tuple[NodeSummary, list[BreadcrumbItem]]:
    assert_can_read(user)
    path, rel_posix = decode_local_id(node_id, settings, must_exist=True)
    try:
        st = path.stat()
    except OSError as exc:
        raise ProblemError(404, "not_found", "Resource not found.") from exc
    summary = _entry_to_summary(path, rel_posix, st, _user_effective_mask_str(user))
    crumbs = get_breadcrumbs(settings, rel_posix)
    return summary, crumbs


def list_recent_files(
    settings: Settings,
    user: User,
    *,
    cursor: str | None = None,
    limit: int = 50,
) -> tuple[list[NodeSummary], str | None]:
    assert_can_read(user)
    root = _drive_root(settings)
    excluded = _excluded_top_names(settings, root)
    eff = _user_effective_mask_str(user)

    files: list[tuple[int, Path, str, os.stat_result]] = []
    visited = 0
    max_visited = 15_000
    stack: list[tuple[Path, str, int]] = [(root, "", 0)]

    while stack and visited < max_visited:
        cur_dir, cur_rel, depth = stack.pop()
        if depth > 5:
            continue
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    visited += 1
                    if visited > max_visited:
                        break
                    try:
                        if not cur_rel and _is_excluded_top_level(entry.name, excluded, Path(entry.path)):
                            continue
                        if entry.is_symlink():
                            continue
                        st = entry.stat(follow_symlinks=False)
                        child_rel = entry.name if not cur_rel else f"{cur_rel}/{entry.name}"
                        if stat.S_ISDIR(st.st_mode):
                            stack.append((Path(entry.path), child_rel, depth + 1))
                        elif stat.S_ISREG(st.st_mode):
                            files.append((st.st_mtime_ns, Path(entry.path), child_rel, st))
                    except OSError:
                        continue
        except OSError:
            continue

    files.sort(key=lambda t: (t[0], t[2]), reverse=True)
    summaries = [_entry_to_summary(p, rel, st, eff) for _, p, rel, st in files[:500]]
    return _paginate(summaries, cursor, limit)


def create_folder(settings: Settings, user: User, *, parent_id: str, name: str) -> CreateFolderResponse:
    assert_can_write(user)
    clean_name, _ = validate_and_normalize_name(name)
    parent_path, parent_rel = decode_local_id(parent_id, settings, must_exist=True)
    if not parent_path.is_dir():
        raise ProblemError(404, "not_found", "Destination folder not found.")

    root = _drive_root(settings)
    if not parent_rel and _is_excluded_top_level(clean_name, _excluded_top_names(settings, root)):
        raise ProblemError(403, "permission_denied", "That folder name is reserved.")

    target = parent_path / clean_name
    if target.exists():
        raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.")
    try:
        target.mkdir(parents=False, exist_ok=False)
        st = target.stat()
    except FileExistsError as exc:
        raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.") from exc
    except OSError as exc:
        raise ProblemError(500, "io_error", f"Unable to create folder: {exc}") from exc

    new_rel = clean_name if not parent_rel else f"{parent_rel}/{clean_name}"
    return CreateFolderResponse(
        id=encode_local_id(new_rel),
        parent_id=encode_local_id(parent_rel),
        name=clean_name,
        blind_submission=False,
        revision=_stat_revision(st),
        created_at=_stat_to_iso(st.st_ctime),
    )


def rename_node(
    settings: Settings,
    user: User,
    *,
    node_id: str,
    new_name: str,
    expected_rev: int,
) -> NodeSummary:
    assert_can_modify(user)
    clean_name, _ = validate_and_normalize_name(new_name)
    src_path, src_rel = decode_local_id(node_id, settings, must_exist=True)
    if not src_rel:
        raise ProblemError(403, "root_immutable", "Root drive cannot be renamed.")

    st = src_path.stat()
    if _stat_revision(st) != expected_rev:
        raise ProblemError(412, "revision_mismatch", "The item was modified by another request. Refresh and retry.")

    parent_rel = "/".join(src_rel.split("/")[:-1])
    root = _drive_root(settings)
    if not parent_rel and _is_excluded_top_level(clean_name, _excluded_top_names(settings, root)):
        raise ProblemError(403, "permission_denied", "That name is reserved.")

    dst_path = src_path.parent / clean_name
    is_case_only = src_path.name.casefold() == clean_name.casefold()
    if not is_case_only and dst_path.exists():
        raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.")

    try:
        if is_case_only and src_path.name != clean_name:
            tmp_path = src_path.parent / f".cc-rename-{uuid.uuid4().hex}"
            os.rename(src_path, tmp_path)
            os.rename(tmp_path, dst_path)
        elif src_path.name != clean_name:
            os.rename(src_path, dst_path)
        new_st = dst_path.stat()
    except OSError as exc:
        raise ProblemError(500, "io_error", f"Failed to rename item: {exc}") from exc

    new_rel = clean_name if not parent_rel else f"{parent_rel}/{clean_name}"
    return _entry_to_summary(dst_path, new_rel, new_st, _user_effective_mask_str(user))


# --- Local Trash (reversible move into <storage_root>\local-trash) ---


def _trash_item_dir(settings: Settings, trash_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f\-]{36}", trash_id):
        raise ProblemError(404, "not_found", "Trashed item not found.")
    return settings.local_trash_dir / trash_id


def trash_node(settings: Settings, user: User, *, node_id: str) -> None:
    assert_can_modify(user)
    src_path, src_rel = decode_local_id(node_id, settings, must_exist=True)
    if not src_rel:
        raise ProblemError(403, "root_immutable", "Root drive cannot be trashed.")

    st = src_path.stat()
    is_dir = stat.S_ISDIR(st.st_mode)
    trash_id = str(uuid.uuid4())
    entry_dir = settings.local_trash_dir / trash_id
    entry_dir.mkdir(parents=True, exist_ok=True)
    payload_path = entry_dir / "item"

    parent_rel = "/".join(src_rel.split("/")[:-1])
    meta = {
        "id": trash_id,
        "original_rel": src_rel,
        "parent_id": encode_local_id(parent_rel),
        "kind": "folder" if is_dir else "file",
        "name": src_path.name,
        "byte_count": None if is_dir else int(st.st_size),
        "trashed_at": utc_now_iso(),
        "trashed_by_id": user.id,
    }
    try:
        shutil.move(str(src_path), str(payload_path))
        (entry_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except OSError as exc:
        shutil.rmtree(entry_dir, ignore_errors=True)
        raise ProblemError(500, "io_error", f"Failed to move item to Trash: {exc}") from exc


def list_trash(
    settings: Settings,
    user: User,
    *,
    cursor: str | None,
    limit: int,
) -> tuple[list[TrashItem], str | None]:
    assert_can_modify(user)
    trash_root = settings.local_trash_dir
    if not trash_root.is_dir():
        return [], None

    items: list[TrashItem] = []
    for entry in trash_root.iterdir():
        meta_file = entry / "meta.json"
        if not meta_file.is_file():
            continue
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            items.append(
                TrashItem(
                    id=meta["id"],
                    parent_id=meta["parent_id"],
                    kind=meta["kind"],
                    name=meta["name"],
                    byte_count=meta.get("byte_count"),
                    trashed_at=meta["trashed_at"],
                    trashed_by_id=meta.get("trashed_by_id", ""),
                    nested_grants_count=0 if (user.role == "admin" and meta["kind"] == "folder") else None,
                )
            )
        except Exception:
            continue

    items.sort(key=lambda t: (t.trashed_at, t.id), reverse=True)
    return _paginate(items, cursor, limit)


def restore_trash_item(
    settings: Settings,
    user: User,
    *,
    trash_id: str,
    new_name: str | None = None,
) -> NodeSummary:
    assert_can_modify(user)
    entry_dir = _trash_item_dir(settings, trash_id)
    meta_file = entry_dir / "meta.json"
    payload_path = entry_dir / "item"
    if not meta_file.is_file() or not payload_path.exists():
        raise ProblemError(404, "not_found", "Trashed item not found.")

    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    orig_rel: str = meta["original_rel"]
    parent_rel = "/".join(orig_rel.split("/")[:-1])
    target_name = validate_and_normalize_name(new_name)[0] if new_name else meta["name"]

    root = _drive_root(settings)
    parent_dir = root.joinpath(*parent_rel.split("/")) if parent_rel else root
    if not parent_dir.is_dir():
        parent_dir.mkdir(parents=True, exist_ok=True)

    dst_path = parent_dir / target_name
    if dst_path.exists():
        raise ProblemError(
            409,
            "name_conflict",
            "An item with that name already exists in the destination folder; supply new_name to restore.",
        )

    shutil.move(str(payload_path), str(dst_path))
    shutil.rmtree(entry_dir, ignore_errors=True)
    st = dst_path.stat()
    restored_rel = target_name if not parent_rel else f"{parent_rel}/{target_name}"
    return _entry_to_summary(dst_path, restored_rel, st, _user_effective_mask_str(user))


def purge_trash_item(settings: Settings, *, trash_id: str, confirm_name: str) -> None:
    entry_dir = _trash_item_dir(settings, trash_id)
    meta_file = entry_dir / "meta.json"
    if not meta_file.is_file():
        raise ProblemError(404, "not_found", "Trashed item not found.")
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    if confirm_name != meta["name"]:
        raise ProblemError(
            422,
            "confirmation_mismatch",
            "Confirmation name does not match the trashed item name.",
            errors=[{"field": "confirm_name", "code": "mismatch", "message": "Must match exact item name."}],
        )
    shutil.rmtree(entry_dir, ignore_errors=False)


# --- Live Local Drive Chunked Uploads ---


def _upload_meta_path(settings: Settings, upload_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f\-]{36}", upload_id):
        raise ProblemError(404, "not_found", "Resource not found.")
    return settings.local_uploads_dir / f"{upload_id}.json"


def _upload_part_path(settings: Settings, upload_id: str) -> Path:
    return settings.staging_dir / f"local-{upload_id}.part"


def _read_upload_meta(settings: Settings, upload_id: str) -> dict[str, Any] | None:
    p = _upload_meta_path(settings, upload_id)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _write_upload_meta(settings: Settings, upload_id: str, meta: dict[str, Any]) -> None:
    settings.local_uploads_dir.mkdir(parents=True, exist_ok=True)
    p = _upload_meta_path(settings, upload_id)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _meta_to_upload_response(meta: dict[str, Any]) -> UploadStatusResponse:
    return UploadStatusResponse(
        id=meta["id"],
        parent_id=meta["parent_id"],
        node_id=meta.get("node_id"),
        reserved_name=meta["reserved_name"],
        blind_submission=False,
        declared_size=meta["declared_size"],
        chunk_size=meta["chunk_size"],
        durable_offset=meta["durable_offset"],
        status=meta["status"],
        failure_code=meta.get("failure_code"),
        expires_at=meta["expires_at"],
        completed_at=meta.get("completed_at"),
    )


def list_active_uploads(settings: Settings, user: User) -> list[UploadStatusResponse]:
    if not settings.local_uploads_dir.is_dir():
        return []
    out: list[UploadStatusResponse] = []
    for f in settings.local_uploads_dir.glob("*.json"):
        try:
            meta = json.loads(f.read_text(encoding="utf-8"))
            if meta.get("status") not in ACTIVE_UPLOAD_STATUSES:
                continue
            if user.role != "admin" and meta.get("owner_id") != user.id:
                continue
            out.append(_meta_to_upload_response(meta))
        except Exception:
            continue
    out.sort(key=lambda u: u.expires_at, reverse=True)
    return out[:20]


def create_upload(
    settings: Settings,
    user: User,
    *,
    parent_id: str,
    name: str,
    declared_size: int,
    client_sha256: str | None,
    declared_mime: str | None,
    idem_key: str,
) -> UploadStatusResponse:
    assert_can_write(user)
    clean_name, _ = validate_and_normalize_name(name)
    parent_path, parent_rel = decode_local_id(parent_id, settings, must_exist=True)
    if not parent_path.is_dir():
        raise ProblemError(404, "not_found", "Destination folder not found.")

    root = _drive_root(settings)
    if not parent_rel and _is_excluded_top_level(clean_name, _excluded_top_names(settings, root)):
        raise ProblemError(403, "permission_denied", "That filename is reserved.")

    if declared_size > settings.cc_max_file_bytes:
        raise ProblemError(413, "payload_too_large", "Declared file size exceeds configured maximum.")

    usage = psutil.disk_usage(str(root))
    if usage.free - declared_size < settings.cc_min_free_bytes:
        raise ProblemError(507, "insufficient_storage", "Insufficient free space on drive.")

    # Idempotent retry check
    settings.local_uploads_dir.mkdir(parents=True, exist_ok=True)
    for f in settings.local_uploads_dir.glob("*.json"):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
            if m.get("owner_id") == user.id and m.get("idempotency_key") == idem_key:
                return _meta_to_upload_response(m)
        except Exception:
            continue

    dst_path = parent_path / clean_name
    if dst_path.exists():
        raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.")

    upload_id = str(uuid.uuid4())
    now_dt = datetime.now(UTC)
    now_iso = format_utc_iso(now_dt)
    expires_iso = format_utc_iso(now_dt + timedelta(seconds=settings.cc_upload_ttl_seconds))

    settings.staging_dir.mkdir(parents=True, exist_ok=True)
    part_path = _upload_part_path(settings, upload_id)
    part_path.write_bytes(b"")

    dest_rel = clean_name if not parent_rel else f"{parent_rel}/{clean_name}"
    meta = {
        "id": upload_id,
        "owner_id": user.id,
        "parent_id": encode_local_id(parent_rel),
        "parent_rel": parent_rel,
        "dest_rel": dest_rel,
        "node_id": None,
        "reserved_name": clean_name,
        "declared_size": declared_size,
        "chunk_size": settings.cc_chunk_bytes,
        "durable_offset": 0,
        "client_sha256": client_sha256,
        "declared_mime": declared_mime,
        "status": "initiated",
        "failure_code": None,
        "idempotency_key": idem_key,
        "parts": {},
        "created_at": now_iso,
        "updated_at": now_iso,
        "expires_at": expires_iso,
        "completed_at": None,
    }
    _write_upload_meta(settings, upload_id, meta)
    return _meta_to_upload_response(meta)


def get_upload(settings: Settings, user: User, upload_id: str) -> UploadStatusResponse:
    meta = _read_upload_meta(settings, upload_id)
    if meta is None or (meta.get("owner_id") != user.id and user.role != "admin"):
        raise ProblemError(404, "not_found", "Resource not found.")
    return _meta_to_upload_response(meta)


async def cancel_upload(settings: Settings, locks: UploadLockManager, user: User, upload_id: str) -> None:
    lock = locks.get_lock(upload_id)
    async with lock:
        meta = _read_upload_meta(settings, upload_id)
        if meta is None or (meta.get("owner_id") != user.id and user.role != "admin"):
            raise ProblemError(404, "not_found", "Resource not found.")
        if meta["status"] in ("completed", "publishing"):
            raise ProblemError(409, "cannot_cancel_upload", "Upload has already completed or is publishing.")
        _upload_part_path(settings, upload_id).unlink(missing_ok=True)
        meta["status"] = "cancelled"
        meta["failure_code"] = "cancelled_by_user"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)
    locks.release(upload_id)


def _write_chunk_sync(part_path: Path, offset: int, data_chunks: list[bytes]) -> None:
    with open(part_path, "r+b") as fh:
        fh.seek(offset)
        for chunk in data_chunks:
            fh.write(chunk)
        fh.flush()
        os.fsync(fh.fileno())


def _truncate_part_sync(part_path: Path, durable_offset: int) -> None:
    with open(part_path, "r+b") as fh:
        fh.truncate(durable_offset)
        fh.flush()
        os.fsync(fh.fileno())


async def receive_upload_part(
    settings: Settings,
    locks: UploadLockManager,
    *,
    upload_id: str,
    owner: User,
    offset: int,
    expected_sha256: str,
    body_stream: AsyncIterator[bytes],
) -> tuple[int, int, bool]:
    lock = locks.get_lock(upload_id)
    async with lock:
        meta = _read_upload_meta(settings, upload_id)
        if meta is None or (meta.get("owner_id") != owner.id and owner.role != "admin"):
            raise ProblemError(404, "not_found", "Resource not found.")
        if meta["status"] not in ("initiated", "uploading"):
            raise ProblemError(409, "invalid_upload_state", "Upload is not accepting parts.")
        if utc_now_iso() >= meta["expires_at"]:
            raise ProblemError(409, "upload_expired", "Upload reservation has expired.")
        assert_can_write(owner)

        parts: dict[str, dict[str, Any]] = meta.get("parts", {})
        durable_offset: int = meta["durable_offset"]
        declared_size: int = meta["declared_size"]
        chunk_size: int = meta["chunk_size"]

        existing_part = parts.get(str(offset))
        if existing_part is not None:
            hasher = hashlib.sha256()
            actual_len = 0
            async for buf in body_stream:
                if not buf:
                    continue
                actual_len += len(buf)
                hasher.update(buf)
            actual_sha = hasher.hexdigest()
            if (
                actual_len == existing_part["byte_length"]
                and actual_sha == existing_part["sha256"]
                and actual_sha == expected_sha256
            ):
                return durable_offset, declared_size, True
            raise ProblemError(409, "part_mismatch", "Duplicate part payload does not match recorded digest.")

        if offset != durable_offset:
            raise ProblemError(409, "offset_mismatch", "Chunk offset does not match durable offset.")

        remaining = declared_size - durable_offset
        max_allowed = min(chunk_size, remaining)
        if max_allowed <= 0:
            raise ProblemError(409, "upload_already_complete", "All declared bytes have already been uploaded.")

        part_path = _upload_part_path(settings, upload_id)
        if not part_path.is_file():
            raise ProblemError(503, "storage_unavailable", "Staging file is unavailable.")

        hasher = hashlib.sha256()
        actual_len = 0
        pending_buf: list[bytes] = []
        pending_bytes = 0
        write_cursor = offset
        try:
            async for chunk in body_stream:
                if not chunk:
                    continue
                actual_len += len(chunk)
                if actual_len > max_allowed:
                    raise ProblemError(413, "payload_too_large", "Part exceeds configured chunk or remaining file size.")
                hasher.update(chunk)
                pending_buf.append(chunk)
                pending_bytes += len(chunk)
                if pending_bytes >= STREAM_BUFFER_BYTES:
                    batch = pending_buf
                    pending_buf = []
                    batch_offset = write_cursor
                    write_cursor += pending_bytes
                    pending_bytes = 0
                    await asyncio.to_thread(_write_chunk_sync, part_path, batch_offset, batch)
            if pending_buf:
                await asyncio.to_thread(_write_chunk_sync, part_path, write_cursor, pending_buf)
        except Exception:
            await asyncio.to_thread(_truncate_part_sync, part_path, durable_offset)
            raise

        if actual_len == 0:
            raise ProblemError(422, "empty_part", "Part body cannot be empty.")

        computed_sha = hasher.hexdigest()
        if computed_sha != expected_sha256:
            await asyncio.to_thread(_truncate_part_sync, part_path, durable_offset)
            raise ProblemError(422, "part_hash_mismatch", "Part SHA-256 digest does not match X-Part-SHA256.")

        new_offset = offset + actual_len
        parts[str(offset)] = {"byte_length": actual_len, "sha256": computed_sha}
        meta["parts"] = parts
        meta["durable_offset"] = new_offset
        meta["status"] = "uploading"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)
        return new_offset, declared_size, False


async def begin_complete_upload(settings: Settings, locks: UploadLockManager, user: User, upload_id: str) -> None:
    lock = locks.get_lock(upload_id)
    async with lock:
        meta = _read_upload_meta(settings, upload_id)
        if meta is None or (meta.get("owner_id") != user.id and user.role != "admin"):
            raise ProblemError(404, "not_found", "Resource not found.")
        assert_can_write(user)
        if meta["status"] not in ("initiated", "uploading"):
            raise ProblemError(409, "invalid_upload_state", f"Upload cannot be completed from state '{meta['status']}'.")
        if meta["durable_offset"] != meta["declared_size"]:
            raise ProblemError(
                409,
                "incomplete_upload",
                f"Upload has only received {meta['durable_offset']} of {meta['declared_size']} bytes.",
            )
        meta["status"] = "completing"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)


async def finalize_local_upload_job(
    settings: Settings,
    locks: UploadLockManager,
    *,
    upload_id: str,
    logger: logging.Logger | None = None,
) -> None:
    meta = _read_upload_meta(settings, upload_id)
    if meta is None or meta["status"] != "completing":
        return

    part_path = _upload_part_path(settings, upload_id)
    if not part_path.is_file():
        meta["status"] = "failed"
        meta["failure_code"] = "staging_missing"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)
        return

    computed_sha, actual_bytes = await asyncio.to_thread(stream_file_sha256_and_size, part_path)
    if actual_bytes != meta["declared_size"]:
        part_path.unlink(missing_ok=True)
        meta["status"] = "failed"
        meta["failure_code"] = "size_mismatch"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)
        return

    client_sha = meta.get("client_sha256")
    if client_sha and computed_sha != client_sha:
        part_path.unlink(missing_ok=True)
        meta["status"] = "failed"
        meta["failure_code"] = "hash_mismatch"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)
        return

    # Optional local offline malware scan
    if settings.cc_scanner_kind != "disabled_for_dev" and settings.cc_scanner_path is not None:
        meta["status"] = "scanning"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)
        scan_res = await scan_file(settings, part_path)
        if scan_res.verdict != "clean":
            part_path.unlink(missing_ok=True)
            meta["status"] = "quarantined"
            meta["failure_code"] = scan_res.code
            meta["updated_at"] = utc_now_iso()
            _write_upload_meta(settings, upload_id, meta)
            return

    meta["status"] = "publishing"
    meta["updated_at"] = utc_now_iso()
    _write_upload_meta(settings, upload_id, meta)

    try:
        root = _drive_root(settings)
        dest_rel: str = meta["dest_rel"]
        dst_path = root.joinpath(*dest_rel.split("/"))
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if dst_path.exists():
            part_path.unlink(missing_ok=True)
            meta["status"] = "failed"
            meta["failure_code"] = "name_conflict"
            meta["updated_at"] = utc_now_iso()
            _write_upload_meta(settings, upload_id, meta)
            return
        await asyncio.to_thread(shutil.move, str(part_path), str(dst_path))
        done_now = utc_now_iso()
        meta["status"] = "completed"
        meta["node_id"] = encode_local_id(dest_rel)
        meta["completed_at"] = done_now
        meta["updated_at"] = done_now
        _write_upload_meta(settings, upload_id, meta)
    except Exception as exc:
        if logger:
            logger.exception("Failed to publish local drive upload %s: %s", upload_id, exc)
        meta["status"] = "failed"
        meta["failure_code"] = "publish_failed"
        meta["updated_at"] = utc_now_iso()
        _write_upload_meta(settings, upload_id, meta)
    finally:
        locks.release(upload_id)


def resolve_local_file_for_download(settings: Settings, user: User, file_id: str) -> tuple[Path, str, int, str, str]:
    """Return (path, filename, size_bytes, detected_mime, etag) for a live local file."""
    assert_can_read(user)
    path, rel_posix = decode_local_id(file_id, settings, must_exist=True)
    if not path.is_file():
        raise ProblemError(404, "not_found", "Resource not found.")
    st = path.stat()
    mime = sniff_mime_type(path, path.name)
    etag = f'"{st.st_size}-{st.st_mtime_ns}"'
    return path, path.name, int(st.st_size), mime, etag


def _unique_copy_target(dst_dir: Path, name: str, is_dir: bool) -> Path:
    cand = dst_dir / name
    if not cand.exists():
        return cand
    if is_dir or "." not in name:
        stem, suffix = name, ""
    else:
        stem, dot, ext = name.rpartition(".")
        suffix = f"{dot}{ext}"
    for i in range(1, 500):
        label = " (copy)" if i == 1 else f" (copy {i})"
        alt = dst_dir / f"{stem}{label}{suffix}"
        if not alt.exists():
            return alt
    raise ProblemError(409, "name_conflict", "Unable to choose unique copy destination name.")


def move_nodes(
    settings: Settings,
    user: User,
    *,
    node_ids: list[str],
    destination_parent_id: str,
) -> list[NodeSummary]:
    assert_can_modify(user)
    dst_dir, dst_rel = decode_local_id(destination_parent_id, settings, must_exist=True)
    if not dst_dir.is_dir():
        raise ProblemError(404, "not_found", "Destination folder not found.")

    dst_resolved = dst_dir.resolve()
    root = _drive_root(settings)
    excluded = _excluded_top_names(settings, root)
    eff = _user_effective_mask_str(user)
    moved: list[NodeSummary] = []

    for nid in node_ids:
        src_path, src_rel = decode_local_id(nid, settings, must_exist=True)
        if not src_rel:
            raise ProblemError(403, "root_immutable", "Cannot move the root drive.")
        src_resolved = src_path.resolve()
        if src_resolved.parent == dst_resolved:
            st = src_path.stat()
            moved.append(_entry_to_summary(src_path, src_rel, st, eff))
            continue
        if src_path.is_dir() and (dst_resolved == src_resolved or dst_resolved.is_relative_to(src_resolved)):
            raise ProblemError(409, "invalid_move", f"Cannot move folder '{src_path.name}' into itself.")
        if not dst_rel and _is_excluded_top_level(src_path.name, excluded):
            raise ProblemError(403, "permission_denied", "Destination name is reserved.")

        target = dst_dir / src_path.name
        if target.exists():
            raise ProblemError(409, "name_conflict", f"'{src_path.name}' already exists in destination folder.")
        shutil.move(str(src_path), str(target))
        new_rel = target.name if not dst_rel else f"{dst_rel}/{target.name}"
        moved.append(_entry_to_summary(target, new_rel, target.stat(), eff))

    return moved


def copy_nodes(
    settings: Settings,
    user: User,
    *,
    node_ids: list[str],
    destination_parent_id: str,
) -> list[NodeSummary]:
    assert_can_modify(user)
    dst_dir, dst_rel = decode_local_id(destination_parent_id, settings, must_exist=True)
    if not dst_dir.is_dir():
        raise ProblemError(404, "not_found", "Destination folder not found.")

    dst_resolved = dst_dir.resolve()
    eff = _user_effective_mask_str(user)
    copied: list[NodeSummary] = []

    for nid in node_ids:
        src_path, src_rel = decode_local_id(nid, settings, must_exist=True)
        if not src_rel:
            raise ProblemError(403, "root_immutable", "Cannot copy the root drive.")
        src_resolved = src_path.resolve()
        if src_path.is_dir() and (dst_resolved == src_resolved or dst_resolved.is_relative_to(src_resolved)):
            raise ProblemError(409, "invalid_copy", f"Cannot copy folder '{src_path.name}' into itself.")

        target = _unique_copy_target(dst_dir, src_path.name, src_path.is_dir())
        if src_path.is_dir():
            shutil.copytree(src_path, target, symlinks=False)
        else:
            shutil.copy2(src_path, target)
        new_rel = target.name if not dst_rel else f"{dst_rel}/{target.name}"
        copied.append(_entry_to_summary(target, new_rel, target.stat(), eff))

    return copied


def save_text_file(settings: Settings, user: User, *, file_id: str, content: str) -> NodeSummary:
    assert_can_modify(user)
    path, rel_posix = decode_local_id(file_id, settings, must_exist=True)
    if not path.is_file():
        raise ProblemError(404, "not_found", "File not found.")
    raw = content.encode("utf-8")
    if len(raw) > 2 * 1024 * 1024:
        raise ProblemError(413, "payload_too_large", "In-browser editor supports files up to 2 MiB.")

    tmp = path.parent / f".cc-edit-{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return _entry_to_summary(path, rel_posix, path.stat(), _user_effective_mask_str(user))


def get_or_create_thumbnail(settings: Settings, user: User, *, file_id: str, width: int = 400) -> tuple[Path, str]:
    from PIL import Image, ImageOps

    assert_can_read(user)
    path, rel_posix = decode_local_id(file_id, settings, must_exist=True)
    if not path.is_file():
        raise ProblemError(404, "not_found", "Resource not found.")

    clamped_w = max(64, min(800, width))
    st = path.stat()
    cache_key = hashlib.sha256(f"{rel_posix}|{st.st_size}|{st.st_mtime_ns}|{clamped_w}".encode("utf-8")).hexdigest()
    thumb_dir = settings.cc_storage_root / "thumbs" / cache_key[:2]
    thumb_path = thumb_dir / f"{cache_key}.webp"

    if thumb_path.is_file():
        return thumb_path, "image/webp"

    thumb_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = thumb_dir / f"{cache_key}-{uuid.uuid4().hex}.tmp"
    try:
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            img.thumbnail((clamped_w, clamped_w), Image.Resampling.LANCZOS)
            img.save(tmp_path, format="WEBP", quality=78, method=4)
        os.replace(tmp_path, thumb_path)
        return thumb_path, "image/webp"
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        raise ProblemError(415, "thumbnail_unsupported", f"Could not generate thumbnail: {exc}") from exc


_COMPRESSED_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mkv", ".mov", ".zip", ".rar", ".7z", ".gz", ".mp3", ".aac", ".pdf"})


def build_zip_archive_for_paths(settings: Settings, paths: list[Path]) -> Path:
    import zipfile

    root = _drive_root(settings)
    excluded = _excluded_top_names(settings, root)
    settings.staging_dir.mkdir(parents=True, exist_ok=True)
    zip_path = settings.staging_dir / f"bundle-{uuid.uuid4().hex}.zip"
    max_files = 3000
    added = 0

    try:
        with zipfile.ZipFile(zip_path, "w", allowZip64=True) as zf:
            for item in paths:
                if item.is_file():
                    comp = zipfile.ZIP_STORED if item.suffix.lower() in _COMPRESSED_EXTS else zipfile.ZIP_DEFLATED
                    zf.write(item, arcname=item.name, compress_type=comp)
                    added += 1
                elif item.is_dir():
                    base_name = item.name
                    for dirpath, dirnames, filenames in os.walk(item):
                        dirnames[:] = [d for d in dirnames if not _is_excluded_top_level(d, excluded)]
                        cur_dir = Path(dirpath)
                        rel_parent = cur_dir.relative_to(item)
                        for fn in filenames:
                            if added >= max_files:
                                break
                            fp = cur_dir / fn
                            if fp.is_symlink():
                                continue
                            arc = str(Path(base_name) / rel_parent / fn).replace("\\", "/")
                            comp = zipfile.ZIP_STORED if fp.suffix.lower() in _COMPRESSED_EXTS else zipfile.ZIP_DEFLATED
                            try:
                                zf.write(fp, arcname=arc, compress_type=comp)
                                added += 1
                            except OSError:
                                continue
                        if added >= max_files:
                            break
        return zip_path
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise


def build_zip_archive(settings: Settings, user: User, *, node_ids: list[str]) -> Path:
    assert_can_read(user)
    if not node_ids:
        raise ProblemError(422, "validation_error", "At least one item is required.")
    resolved_paths: list[Path] = []
    for nid in node_ids[:200]:
        p, rel = decode_local_id(nid, settings, must_exist=True)
        if not rel:
            raise ProblemError(403, "root_immutable", "Cannot zip the entire root drive.")
        resolved_paths.append(p)
    return build_zip_archive_for_paths(settings, resolved_paths)
