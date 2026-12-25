"""Expiring public share links for Live Local Drive files & folders."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import AppRuntime, get_runtime, require_auth, require_mutation_auth
from app.api.errors import ProblemError, get_request_id
from app.db.engine import write_transaction
from app.db.models import format_utc_iso, parse_utc_iso, utc_now_iso
from app.security.passwords import hash_password_sync, verify_password_sync
from app.security.sessions import AuthenticatedContext
from app.services.audit import record_audit_event
from app.storage import local_drive
from app.storage.integrity import STREAM_BUFFER_BYTES, classify_preview_policy
from app.storage.names import safe_content_disposition
from app.storage.transfers import parse_single_byte_range

router = APIRouter(tags=["Shares"])
_SHARES_LOCK = threading.Lock()


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=False)


class CreateShareRequest(_Strict):
    node_id: str = Field(min_length=1, max_length=1024)
    expires_hours: int = Field(default=24, ge=1, le=24 * 90)
    password: str | None = Field(default=None, max_length=128)


class ShareLinkItem(_Strict):
    token: str
    url: str
    node_id: str
    name: str
    kind: str
    expires_at: str
    has_password: bool
    created_at: str


class ShareListResponse(_Strict):
    items: list[ShareLinkItem]


class PublicShareMetaResponse(_Strict):
    token: str
    name: str
    kind: str
    byte_count: int | None
    detected_mime: str | None
    expires_at: str
    password_required: bool
    unlocked: bool


class UnlockShareRequest(_Strict):
    password: str = Field(min_length=1, max_length=128)


class UnlockShareResponse(_Strict):
    access_token: str
    expires_at: str


def _shares_file(rt: AppRuntime) -> Path:
    return rt.settings.cc_storage_root / "local-shares.json"


def _load_shares(rt: AppRuntime) -> dict[str, dict[str, Any]]:
    path = _shares_file(rt)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {}


def _save_shares(rt: AppRuntime, data: dict[str, dict[str, Any]]) -> None:
    path = _shares_file(rt)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _prune_expired(data: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    now_dt = datetime.now(UTC)
    out: dict[str, dict[str, Any]] = {}
    for k, v in data.items():
        try:
            if parse_utc_iso(v["expires_at"]) > now_dt:
                out[k] = v
        except Exception:
            continue
    return out


def _sign_access_token(rt: AppRuntime, token: str, exp_unix: int) -> str:
    msg = f"share:{token}:{exp_unix}".encode("utf-8")
    sig = hmac.new(rt.keyring.active.csrf_key, msg, hashlib.sha256).hexdigest()
    return f"{exp_unix}.{sig}"


def _verify_access_token(rt: AppRuntime, token: str, provided: str | None) -> bool:
    if not provided or "." not in provided:
        return False
    exp_s, _, sig = provided.partition(".")
    if not exp_s.isdigit():
        return False
    exp_unix = int(exp_s)
    if exp_unix < int(time.time()):
        return False
    expected = _sign_access_token(rt, token, exp_unix).partition(".")[2]
    return hmac.compare_digest(sig, expected)


def _get_active_share(rt: AppRuntime, token: str) -> dict[str, Any]:
    with _SHARES_LOCK:
        shares = _load_shares(rt)
        entry = shares.get(token)
    if entry is None:
        raise ProblemError(404, "not_found", "Share link not found or expired.")
    try:
        if parse_utc_iso(entry["expires_at"]) <= datetime.now(UTC):
            raise ProblemError(404, "not_found", "Share link has expired.")
    except ProblemError:
        raise
    except Exception as exc:
        raise ProblemError(404, "not_found", "Share link not found.") from exc
    return entry


@router.post("/shares", response_model=ShareLinkItem, status_code=201)
async def create_share(
    body: CreateShareRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> ShareLinkItem:
    if not rt.settings.is_local_drive_mode:
        raise ProblemError(400, "unsupported_mode", "Share links require Live Local Drive mode.")
    local_drive.assert_can_read(ctx.user)
    path, rel_posix = local_drive.decode_local_id(body.node_id, rt.settings, must_exist=True)
    if not rel_posix:
        raise ProblemError(403, "root_immutable", "Cannot share the entire root drive.")

    token = secrets.token_urlsafe(18)
    now_dt = datetime.now(UTC)
    created_iso = format_utc_iso(now_dt)
    expires_iso = format_utc_iso(now_dt + timedelta(hours=body.expires_hours))
    pw_hash = hash_password_sync(body.password) if (body.password and body.password.strip()) else None
    kind = "folder" if path.is_dir() else "file"

    entry = {
        "token": token,
        "node_id": local_drive.encode_local_id(rel_posix),
        "rel_posix": rel_posix,
        "name": path.name,
        "kind": kind,
        "creator_id": ctx.user.id,
        "password_hash": pw_hash,
        "created_at": created_iso,
        "expires_at": expires_iso,
    }
    with _SHARES_LOCK:
        shares = _prune_expired(_load_shares(rt))
        shares[token] = entry
        _save_shares(rt, shares)

    with write_transaction(rt.session_factory) as db:
        record_audit_event(
            db,
            action="share.create",
            result="success",
            actor_id=ctx.user.id,
            target_type="share",
            target_id=token,
            request_id=get_request_id(request),
            context={"name": path.name, "expires_at": expires_iso, "has_password": bool(pw_hash)},
            logger=rt.logger,
        )

    return ShareLinkItem(
        token=token,
        url=f"{rt.settings.cc_ui_origin}/s/{token}",
        node_id=entry["node_id"],
        name=entry["name"],
        kind=kind,
        expires_at=expires_iso,
        has_password=bool(pw_hash),
        created_at=created_iso,
    )


@router.get("/shares", response_model=ShareListResponse)
async def list_shares(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> ShareListResponse:
    with _SHARES_LOCK:
        shares = _prune_expired(_load_shares(rt))
        _save_shares(rt, shares)

    items: list[ShareLinkItem] = []
    for entry in shares.values():
        if ctx.user.role != "admin" and entry.get("creator_id") != ctx.user.id:
            continue
        items.append(
            ShareLinkItem(
                token=entry["token"],
                url=f"{rt.settings.cc_ui_origin}/s/{entry['token']}",
                node_id=entry["node_id"],
                name=entry["name"],
                kind=entry["kind"],
                expires_at=entry["expires_at"],
                has_password=bool(entry.get("password_hash")),
                created_at=entry["created_at"],
            )
        )
    items.sort(key=lambda x: x.created_at, reverse=True)
    return ShareListResponse(items=items)


@router.delete("/shares/{token}", status_code=204)
async def revoke_share(
    token: str,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> None:
    with _SHARES_LOCK:
        shares = _load_shares(rt)
        entry = shares.get(token)
        if entry is None:
            raise ProblemError(404, "not_found", "Share link not found.")
        if ctx.user.role != "admin" and entry.get("creator_id") != ctx.user.id:
            raise ProblemError(404, "not_found", "Share link not found.")
        shares.pop(token, None)
        _save_shares(rt, shares)

    with write_transaction(rt.session_factory) as db:
        record_audit_event(
            db,
            action="share.revoke",
            result="success",
            actor_id=ctx.user.id,
            target_type="share",
            target_id=token,
            request_id=get_request_id(request),
            logger=rt.logger,
        )


@router.get("/public/shares/{token}", response_model=PublicShareMetaResponse)
async def get_public_share(
    token: str,
    access: str | None = Query(default=None),
    rt: AppRuntime = Depends(get_runtime),
) -> PublicShareMetaResponse:
    entry = _get_active_share(rt, token)
    path, _ = local_drive.decode_local_id(entry["node_id"], rt.settings, must_exist=True)
    pw_required = bool(entry.get("password_hash"))
    unlocked = (not pw_required) or _verify_access_token(rt, token, access)

    is_dir = path.is_dir()
    byte_count = None if is_dir else int(path.stat().st_size)
    mime = None if is_dir else local_drive._guess_mime(path.name)
    return PublicShareMetaResponse(
        token=token,
        name=path.name,
        kind="folder" if is_dir else "file",
        byte_count=byte_count,
        detected_mime=mime,
        expires_at=entry["expires_at"],
        password_required=pw_required,
        unlocked=unlocked,
    )


@router.post("/public/shares/{token}/unlock", response_model=UnlockShareResponse)
async def unlock_public_share(
    token: str,
    body: UnlockShareRequest,
    rt: AppRuntime = Depends(get_runtime),
) -> UnlockShareResponse:
    entry = _get_active_share(rt, token)
    pw_hash = entry.get("password_hash")
    if pw_hash:
        vr = verify_password_sync(pw_hash, body.password)
        if not vr.valid:
            raise ProblemError(403, "invalid_share_password", "Incorrect share password.")
    exp_unix = int(time.time()) + 3600
    signed = _sign_access_token(rt, token, exp_unix)
    return UnlockShareResponse(
        access_token=signed,
        expires_at=format_utc_iso(datetime.fromtimestamp(exp_unix, tz=UTC)),
    )


@router.get("/public/shares/{token}/download")
async def download_public_share(
    token: str,
    background_tasks: BackgroundTasks,
    access: str | None = Query(default=None),
    inline: bool = Query(default=False),
    range_header: str | None = Header(default=None, alias="Range"),
    rt: AppRuntime = Depends(get_runtime),
):
    entry = _get_active_share(rt, token)
    if entry.get("password_hash") and not _verify_access_token(rt, token, access):
        raise ProblemError(403, "share_locked", "Password required to access this share link.")

    path, _ = local_drive.decode_local_id(entry["node_id"], rt.settings, must_exist=True)
    if path.is_dir():
        zip_path = local_drive.build_zip_archive_for_paths(rt.settings, [path])
        background_tasks.add_task(lambda p: p.unlink(missing_ok=True), zip_path)
        return FileResponse(
            path=zip_path,
            media_type="application/zip",
            filename=f"{path.name}.zip",
            headers={"Cache-Control": "private, no-store"},
        )

    st = path.stat()
    total_size = int(st.st_size)
    mime = local_drive._guess_mime(path.name)
    if inline:
        policy = classify_preview_policy(mime, path.name, total_size)
        content_type = policy.content_type
        disposition = safe_content_disposition(path.name, inline=policy.inline)
        extra_headers = {"Content-Security-Policy": policy.csp}
    else:
        content_type = "application/octet-stream"
        disposition = safe_content_disposition(path.name, inline=False)
        extra_headers = {}

    def _iter_slice(start: int, length: int):
        with open(path, "rb") as fh:
            fh.seek(start)
            rem = length
            while rem > 0:
                buf = fh.read(min(STREAM_BUFFER_BYTES, rem))
                if not buf:
                    break
                rem -= len(buf)
                yield buf

    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": disposition,
        "Cache-Control": "private, no-store",
        **extra_headers,
    }
    if range_header:
        try:
            start, end = parse_single_byte_range(range_header, total_size)
        except Exception as exc:
            raise ProblemError(
                416,
                "range_not_satisfiable",
                "Requested byte range cannot be satisfied.",
                headers={"Content-Range": f"bytes */{total_size}"},
            ) from exc
        slice_len = end - start + 1
        return StreamingResponse(
            _iter_slice(start, slice_len),
            status_code=206,
            media_type=content_type,
            headers={**base_headers, "Content-Range": f"bytes {start}-{end}/{total_size}", "Content-Length": str(slice_len)},
        )

    return StreamingResponse(
        _iter_slice(0, total_size),
        status_code=200,
        media_type=content_type,
        headers={**base_headers, "Content-Length": str(total_size)},
    )
