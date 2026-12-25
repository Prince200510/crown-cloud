"""Authorized streaming file downloads and safe previews with single byte ranges and mid-stream rechecks."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select

from app.api.dependencies import (
    AppRuntime,
    get_runtime,
    require_auth,
    require_mutation_auth,
    require_objects_volume,
)
from app.api.errors import ProblemError, get_request_id
from app.api.schemas.models import NodeSummary, SaveTextRequest, ZipDownloadRequest
from app.db.engine import read_session, write_transaction
from app.db.models import Node, SessionRecord, StorageObject, User
from app.security.policy import MASK_R, resolve_node_access
from app.security.sessions import AuthenticatedContext
from app.services.audit import record_audit_event
from app.storage import local_drive
from app.storage.integrity import STREAM_BUFFER_BYTES, classify_preview_policy
from app.storage.names import safe_content_disposition
from app.storage.transfers import parse_single_byte_range
from app.storage.volume import VolumeHealth, assert_no_reparse_ancestors, derive_object_path

router = APIRouter(prefix="/files", tags=["Transfer"])

RECHECK_BYTE_INTERVAL = 16 * 1024 * 1024  # Recheck authorization every 16 MiB
RECHECK_TIME_INTERVAL = 15.0  # or every 15 seconds during slow streams


def _load_authorized_file(
    rt: AppRuntime,
    ctx: AuthenticatedContext,
    file_id: str,
) -> tuple[Node, StorageObject, Path]:
    with read_session(rt.session_factory) as db:
        row = db.execute(
            select(Node, StorageObject)
            .join(StorageObject, StorageObject.id == Node.object_id)
            .where(Node.id == file_id, Node.kind == "file")
        ).first()
        if row is None:
            raise ProblemError(404, "not_found", "Resource not found.")
        node, obj = row
        acc = resolve_node_access(db, ctx.user, node)
        if not acc.exists_active or not acc.can_read:
            raise ProblemError(404, "not_found", "Resource not found.")
        if obj.state != "ready":
            raise ProblemError(503, "object_unavailable", "Requested file object is currently unavailable.")

    obj_path = derive_object_path(rt.settings.objects_dir, obj.id)
    assert_no_reparse_ancestors(obj_path, rt.settings.cc_storage_root)
    if not obj_path.is_file():
        raise ProblemError(503, "object_unavailable", "Requested file object is currently unavailable.")
    return node, obj, obj_path


def _recheck_live_read(rt: AppRuntime, *, user_id: str, session_id: str, file_id: str) -> bool:
    """Verify session, user active state, auth_version, and folder R grant mid-stream."""
    with read_session(rt.session_factory) as db:
        row = db.execute(
            select(SessionRecord, User)
            .join(User, User.id == SessionRecord.user_id)
            .where(SessionRecord.id == session_id, User.id == user_id)
        ).first()
        if row is None:
            return False
        sess, user = row
        if (
            sess.revoked_at is not None
            or user.active != 1
            or user.deleted_at is not None
            or sess.auth_version != user.auth_version
        ):
            return False
        if rt.settings.is_local_drive_mode:
            return user.role == "admin" or (user.capability_mask & MASK_R) != 0
        node = db.execute(select(Node).where(Node.id == file_id, Node.kind == "file")).scalar_one_or_none()
        if node is None:
            return False
        acc = resolve_node_access(db, user, node)
        return acc.exists_active and acc.can_read


def _read_slice_sync(fh, count: int) -> bytes:
    return fh.read(count)


async def _stream_file_range(
    rt: AppRuntime,
    *,
    obj_path: Path,
    start: int,
    length: int,
    user_id: str,
    session_id: str,
    file_id: str,
    action: str,
    request_id: str,
) -> AsyncIterator[bytes]:
    sent = 0
    since_recheck_bytes = 0
    last_recheck = time.monotonic()
    aborted = False

    fh = open(obj_path, "rb")
    try:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            now_mono = time.monotonic()
            if since_recheck_bytes >= RECHECK_BYTE_INTERVAL or (now_mono - last_recheck) >= RECHECK_TIME_INTERVAL:
                still_ok = await asyncio.to_thread(
                    _recheck_live_read, rt, user_id=user_id, session_id=session_id, file_id=file_id
                )
                if not still_ok:
                    aborted = True
                    break
                since_recheck_bytes = 0
                last_recheck = now_mono

            to_read = min(STREAM_BUFFER_BYTES, remaining)
            chunk = await asyncio.to_thread(_read_slice_sync, fh, to_read)
            if not chunk:
                break
            remaining -= len(chunk)
            sent += len(chunk)
            since_recheck_bytes += len(chunk)
            rt.transfer_counters.add_sent(len(chunk))
            yield chunk
    finally:
        fh.close()
        with write_transaction(rt.session_factory) as db:
            record_audit_event(
                db,
                action=f"{action}_aborted" if aborted else action,
                result="denied" if aborted else "success",
                actor_id=user_id,
                target_type="node",
                target_id=file_id,
                bytes_count=sent,
                request_id=request_id,
                context={"range_start": start, "requested_bytes": length},
                logger=rt.logger,
            )


def _serve_file(
    *,
    request: Request,
    rt: AppRuntime,
    ctx: AuthenticatedContext,
    file_id: str,
    range_header: str | None,
    is_preview: bool,
    head_only: bool,
) -> Response:
    if rt.settings.is_local_drive_mode:
        obj_path, file_name, total_size, detected_mime, etag_val = local_drive.resolve_local_file_for_download(
            rt.settings, ctx.user, file_id
        )
        target_node_id = file_id
    else:
        node, obj, obj_path = _load_authorized_file(rt, ctx, file_id)
        file_name = node.name
        total_size = obj.byte_count
        detected_mime = obj.detected_mime
        etag_val = f'"{obj.sha256}"'
        target_node_id = node.id
    rid = get_request_id(request)

    if is_preview:
        policy = classify_preview_policy(detected_mime, file_name, total_size)
        content_type = policy.content_type
        disposition = safe_content_disposition(file_name, inline=policy.inline)
        extra_csp = {"Content-Security-Policy": policy.csp}
    else:
        content_type = "application/octet-stream"
        disposition = safe_content_disposition(file_name, inline=False)
        extra_csp = {}

    base_headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Request-Id": rid,
        "Accept-Ranges": "bytes",
        "Content-Disposition": disposition,
        "ETag": etag_val,
        **extra_csp,
    }

    if range_header and not head_only:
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
        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{total_size}",
            "Content-Length": str(slice_len),
        }
        return StreamingResponse(
            _stream_file_range(
                rt,
                obj_path=obj_path,
                start=start,
                length=slice_len,
                user_id=ctx.user.id,
                session_id=ctx.session.id,
                file_id=target_node_id,
                action="file.preview" if is_preview else "file.download",
                request_id=rid,
            ),
            status_code=206,
            media_type=content_type,
            headers=headers,
        )

    headers = {**base_headers, "Content-Length": str(total_size)}
    if head_only:
        return Response(status_code=200, media_type=content_type, headers=headers)

    return StreamingResponse(
        _stream_file_range(
            rt,
            obj_path=obj_path,
            start=0,
            length=total_size,
            user_id=ctx.user.id,
            session_id=ctx.session.id,
            file_id=target_node_id,
            action="file.preview" if is_preview else "file.download",
            request_id=rid,
        ),
        status_code=200,
        media_type=content_type,
        headers=headers,
    )


@router.get("/{id}/content")
async def download_file_content(
    id: str,
    request: Request,
    range_header: str | None = Header(default=None, alias="Range"),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> Response:
    return _serve_file(
        request=request, rt=rt, ctx=ctx, file_id=id, range_header=range_header, is_preview=False, head_only=False
    )


@router.head("/{id}/content")
async def head_file_content(
    id: str,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> Response:
    return _serve_file(
        request=request, rt=rt, ctx=ctx, file_id=id, range_header=None, is_preview=False, head_only=True
    )


@router.get("/{id}/preview")
async def preview_file(
    id: str,
    request: Request,
    range_header: str | None = Header(default=None, alias="Range"),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> Response:
    return _serve_file(
        request=request, rt=rt, ctx=ctx, file_id=id, range_header=range_header, is_preview=True, head_only=False
    )


@router.head("/{id}/preview")
async def head_file_preview(
    id: str,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> Response:
    return _serve_file(
        request=request, rt=rt, ctx=ctx, file_id=id, range_header=None, is_preview=True, head_only=True
    )


@router.get("/{id}/thumb")
async def get_file_thumbnail(
    id: str,
    w: int = Query(default=400, ge=64, le=800),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
):
    if not rt.settings.is_local_drive_mode:
        raise ProblemError(404, "not_found", "Thumbnails require Live Local Drive mode.")
    thumb_path, media_type = await asyncio.to_thread(
        local_drive.get_or_create_thumbnail, rt.settings, ctx.user, file_id=id, width=w
    )
    return FileResponse(path=thumb_path, media_type=media_type)


@router.put("/{id}/text", response_model=NodeSummary)
async def save_text_content(
    id: str,
    body: SaveTextRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> NodeSummary:
    if not rt.settings.is_local_drive_mode:
        raise ProblemError(400, "unsupported_mode", "Inline editing requires Live Local Drive mode.")
    summary = await asyncio.to_thread(
        local_drive.save_text_file, rt.settings, ctx.user, file_id=id, content=body.content
    )
    with write_transaction(rt.session_factory) as db:
        record_audit_event(
            db,
            action="file.edit_text",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=summary.id,
            bytes_count=summary.byte_count,
            request_id=get_request_id(request),
            logger=rt.logger,
        )
    return summary


@router.post("/zip")
async def download_zip_bundle(
    body: ZipDownloadRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
):
    if not rt.settings.is_local_drive_mode:
        raise ProblemError(400, "unsupported_mode", "ZIP bundle download requires Live Local Drive mode.")
    zip_path = await asyncio.to_thread(local_drive.build_zip_archive, rt.settings, ctx.user, node_ids=body.node_ids)
    zip_size = zip_path.stat().st_size if zip_path.is_file() else 0
    background_tasks.add_task(lambda p: p.unlink(missing_ok=True), zip_path)
    out_name = (body.filename or "CrownCloud-Archive").strip().replace("/", "_").replace("\\", "_")
    if not out_name.lower().endswith(".zip"):
        out_name = f"{out_name}.zip"
    with write_transaction(rt.session_factory) as db:
        record_audit_event(
            db,
            action="file.download_zip",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=body.node_ids[0],
            bytes_count=zip_size,
            request_id=get_request_id(request),
            context={"count": len(body.node_ids)},
            logger=rt.logger,
        )
    return FileResponse(path=zip_path, media_type="application/zip", filename=out_name)
