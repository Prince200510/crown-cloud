"""Chunked resumable upload routes (/api/v1/uploads)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, Response
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import (
    AppRuntime,
    get_runtime,
    require_auth,
    require_mutation_auth,
    require_objects_volume,
)
from app.api.errors import ProblemError, get_request_id
from app.api.schemas.models import (
    CreateUploadRequest,
    UploadAcceptedResponse,
    UploadPartAckResponse,
    UploadStatusResponse,
)
from app.db.engine import read_session, write_transaction
from app.db.models import (
    Job,
    Node,
    StorageObject,
    Upload,
    format_utc_iso,
    utc_now_iso,
)
from app.security.policy import resolve_folder_access
from app.security.sessions import AuthenticatedContext
from app.services.audit import record_audit_event
from app.storage import local_drive
from app.storage.names import apply_blind_suffix, validate_and_normalize_name
from app.storage.transfers import (
    check_upload_capacity,
    finalize_upload_job,
    precreate_staging_part,
    receive_upload_part,
    staging_part_path,
)
from app.storage.volume import VolumeHealth

router = APIRouter(prefix="/uploads", tags=["Transfer"])

MAX_DEPTH = 64


def to_upload_status(up: Upload) -> UploadStatusResponse:
    return UploadStatusResponse(
        id=up.id,
        parent_id=up.parent_id,
        node_id=up.node_id,
        reserved_name=up.reserved_name,
        blind_submission=bool(up.blind_submission),
        declared_size=up.declared_size,
        chunk_size=up.chunk_size,
        durable_offset=up.durable_offset,
        status=up.status,  # type: ignore[arg-type]
        failure_code=up.failure_code,
        expires_at=up.expires_at,
        completed_at=up.completed_at,
    )


@router.post("", response_model=UploadStatusResponse, status_code=201)
async def create_upload(
    body: CreateUploadRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> UploadStatusResponse:
    if not idempotency_key or not (8 <= len(idempotency_key.strip()) <= 128):
        raise ProblemError(
            422,
            "validation_error",
            "Idempotency-Key header (8-128 chars) is required.",
            errors=[{"field": "Idempotency-Key", "code": "invalid_header", "message": "Required 8-128 chars."}],
        )
    idem_key = idempotency_key.strip()
    if rt.settings.is_local_drive_mode:
        res = local_drive.create_upload(
            rt.settings,
            ctx.user,
            parent_id=body.parent_id,
            name=body.name,
            declared_size=body.declared_size,
            client_sha256=body.client_sha256,
            declared_mime=body.declared_mime,
            idem_key=idem_key,
        )
        with write_transaction(rt.session_factory) as db:
            record_audit_event(
                db,
                action="upload.initiated",
                result="success",
                actor_id=ctx.user.id,
                target_type="upload",
                target_id=res.id,
                bytes_count=body.declared_size,
                request_id=get_request_id(request),
                context={"parent_id": res.parent_id, "local_drive": True},
                logger=rt.logger,
            )
        return res
    base_name, base_key = validate_and_normalize_name(body.name)
    rid = get_request_id(request)
    now_dt = datetime.now(UTC)
    now_iso = format_utc_iso(now_dt)
    expires_iso = format_utc_iso(now_dt + timedelta(seconds=rt.settings.cc_upload_ttl_seconds))

    with write_transaction(rt.session_factory) as db:
        # Idempotent retry check for same owner + Idempotency-Key
        existing = db.execute(
            select(Upload).where(Upload.owner_id == ctx.user.id, Upload.idempotency_key == idem_key)
        ).scalar_one_or_none()
        if existing is not None:
            return to_upload_status(existing)

        parent_node = db.execute(
            select(Node).where(Node.id == body.parent_id, Node.kind == "folder")
        ).scalar_one_or_none()
        if parent_node is None:
            raise ProblemError(404, "not_found", "Resource not found.")

        acc = resolve_folder_access(db, ctx.user, parent_node.id)
        if not acc.exists_active:
            raise ProblemError(404, "not_found", "Resource not found.")
        if not acc.can_write:
            if acc.can_read:
                raise ProblemError(403, "permission_denied", "Write permission is required to upload here.")
            raise ProblemError(404, "not_found", "Resource not found.")
        if parent_node.depth >= MAX_DEPTH:
            raise ProblemError(422, "max_depth_exceeded", "Maximum folder nesting depth reached.")

        check_upload_capacity(db, rt.settings, user=ctx.user, declared_size=body.declared_size)

        is_blind = acc.is_blind_write
        final_name = base_name
        final_key = base_key
        if is_blind:
            chosen: tuple[str, str] | None = None
            for _ in range(5):
                cand_name, cand_key = apply_blind_suffix(base_name, is_file=True)
                clash = db.execute(
                    select(Node.id).where(
                        Node.parent_id == parent_node.id,
                        Node.name_key == cand_key,
                        Node.state.in_(("pending", "active")),
                    )
                ).first()
                if clash is None:
                    chosen = (cand_name, cand_key)
                    break
            if chosen is None:
                raise ProblemError(503, "service_unavailable", "Unable to reserve unique blind filename.")
            final_name, final_key = chosen
        else:
            clash = db.execute(
                select(Node.id).where(
                    Node.parent_id == parent_node.id,
                    Node.name_key == base_key,
                    Node.state.in_(("pending", "active")),
                )
            ).first()
            if clash is not None:
                raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.")

        object_id = str(uuid.uuid4())
        node_id = str(uuid.uuid4())
        upload_id = str(uuid.uuid4())

        db.add(
            StorageObject(
                id=object_id,
                byte_count=body.declared_size,
                sha256=None,
                detected_mime=None,
                state="staging",
                created_at=now_iso,
            )
        )
        db.flush()
        db.add(
            Node(
                id=node_id,
                parent_id=parent_node.id,
                kind="file",
                name=final_name,
                name_key=final_key,
                creator_id=ctx.user.id,
                object_id=object_id,
                state="pending",
                revision=1,
                depth=parent_node.depth + 1,
                created_at=now_iso,
                modified_at=now_iso,
            )
        )
        try:
            db.flush()
        except IntegrityError as exc:
            raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.") from exc
        up = Upload(
            id=upload_id,
            owner_id=ctx.user.id,
            parent_id=parent_node.id,
            node_id=node_id,
            object_id=object_id,
            reserved_name=final_name,
            reserved_name_key=final_key,
            blind_submission=1 if is_blind else 0,
            declared_size=body.declared_size,
            chunk_size=rt.settings.cc_chunk_bytes,
            durable_offset=0,
            client_sha256=body.client_sha256,
            declared_mime=body.declared_mime,
            status="initiated",
            idempotency_key=idem_key,
            created_at=now_iso,
            updated_at=now_iso,
            expires_at=expires_iso,
        )
        db.add(up)
        try:
            db.flush()
        except IntegrityError as exc:
            raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.") from exc

        # Pre-create exclusive empty .part file on the same NTFS volume
        precreate_staging_part(rt.settings, object_id)

        record_audit_event(
            db,
            action="upload.initiated",
            result="success",
            actor_id=ctx.user.id,
            target_type="upload",
            target_id=upload_id,
            bytes_count=body.declared_size,
            request_id=rid,
            context={"parent_id": parent_node.id, "blind_submission": is_blind},
            logger=rt.logger,
        )

    return to_upload_status(up)


@router.get("/{id}", response_model=UploadStatusResponse)
async def get_upload_status(
    id: str,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> UploadStatusResponse:
    if rt.settings.is_local_drive_mode:
        return local_drive.get_upload(rt.settings, ctx.user, id)
    with read_session(rt.session_factory) as db:
        up = db.execute(select(Upload).where(Upload.id == id)).scalar_one_or_none()
        if up is None or (up.owner_id != ctx.user.id and ctx.user.role != "admin"):
            raise ProblemError(404, "not_found", "Resource not found.")
        return to_upload_status(up)


@router.delete("/{id}", status_code=204)
async def cancel_upload(
    id: str,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> Response:
    rid = get_request_id(request)
    if rt.settings.is_local_drive_mode:
        await local_drive.cancel_upload(rt.settings, rt.upload_locks, ctx.user, id)
        response.status_code = 204
        return response
    now = utc_now_iso()
    lock = rt.upload_locks.get_lock(id)
    async with lock:
        with write_transaction(rt.session_factory) as db:
            up = db.execute(select(Upload).where(Upload.id == id)).scalar_one_or_none()
            if up is None or (up.owner_id != ctx.user.id and ctx.user.role != "admin"):
                raise ProblemError(404, "not_found", "Resource not found.")
            if up.status in ("completed", "publishing"):
                raise ProblemError(409, "cannot_cancel_upload", "Upload has already completed or is publishing.")
            if up.status not in ("cancelled", "expired", "failed", "quarantined"):
                staging_part_path(rt.settings, up.object_id).unlink(missing_ok=True)
                old_nid = up.node_id
                up.status = "cancelled"
                up.failure_code = "cancelled_by_user"
                up.node_id = None
                up.updated_at = now
                db.add(up)
                db.flush()
                if old_nid:
                    db.execute(delete(Node).where(Node.id == old_nid, Node.state == "pending"))
                db.execute(update(StorageObject).where(StorageObject.id == up.object_id).values(state="aborted"))
                record_audit_event(
                    db,
                    action="upload.cancelled",
                    result="success",
                    actor_id=ctx.user.id,
                    target_type="upload",
                    target_id=up.id,
                    request_id=rid,
                    logger=rt.logger,
                )
    rt.upload_locks.release(id)
    response.status_code = 204
    return response


@router.put("/{id}/parts/{offset}", response_model=UploadPartAckResponse)
async def upload_part(
    id: str,
    offset: int,
    request: Request,
    x_part_sha256: str | None = Header(default=None, alias="X-Part-SHA256"),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> UploadPartAckResponse:
    if offset < 0:
        raise ProblemError(422, "validation_error", "Offset must be non-negative.")
    if not x_part_sha256 or len(x_part_sha256) != 64 or any(c not in "0123456789abcdef" for c in x_part_sha256):
        raise ProblemError(
            422,
            "validation_error",
            "X-Part-SHA256 must be a 64-character lowercase hex SHA-256 digest.",
            errors=[{"field": "X-Part-SHA256", "code": "invalid_sha256", "message": "Expected 64 lowercase hex chars."}],
        )

    if rt.settings.is_local_drive_mode:
        durable_offset, declared_size, dup = await local_drive.receive_upload_part(
            rt.settings,
            rt.upload_locks,
            upload_id=id,
            owner=ctx.user,
            offset=offset,
            expected_sha256=x_part_sha256,
            body_stream=request.stream(),
        )
        if not dup:
            rt.transfer_counters.add_received(durable_offset - offset)
        return UploadPartAckResponse(
            upload_id=id,
            durable_offset=durable_offset,
            declared_size=declared_size,
            duplicate_ack=dup,
        )

    durable_offset, declared_size, dup = await receive_upload_part(
        rt.session_factory,
        rt.settings,
        rt.upload_locks,
        upload_id=id,
        owner=ctx.user,
        offset=offset,
        expected_sha256=x_part_sha256,
        body_stream=request.stream(),
    )
    if not dup:
        rt.transfer_counters.add_received(durable_offset - offset)
    return UploadPartAckResponse(
        upload_id=id,
        durable_offset=durable_offset,
        declared_size=declared_size,
        duplicate_ack=dup,
    )


@router.post("/{id}/complete", response_model=UploadAcceptedResponse, status_code=202)
async def complete_upload(
    id: str,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> UploadAcceptedResponse:
    rid = get_request_id(request)
    now = utc_now_iso()
    job_run_id = str(uuid.uuid4())

    if rt.settings.is_local_drive_mode:
        await local_drive.begin_complete_upload(rt.settings, rt.upload_locks, ctx.user, id)
        background_tasks.add_task(
            local_drive.finalize_local_upload_job,
            rt.settings,
            rt.upload_locks,
            upload_id=id,
            logger=rt.logger,
        )
        status_url = f"/api/v1/uploads/{id}"
        response.headers["Location"] = status_url
        return UploadAcceptedResponse(
            upload_id=id,
            job_run_id=job_run_id,
            status="completing",
            status_url=status_url,
        )

    lock = rt.upload_locks.get_lock(id)
    async with lock:
        with write_transaction(rt.session_factory) as db:
            up = db.execute(select(Upload).where(Upload.id == id)).scalar_one_or_none()
            if up is None or (up.owner_id != ctx.user.id and ctx.user.role != "admin"):
                raise ProblemError(404, "not_found", "Resource not found.")
            acc = resolve_folder_access(db, ctx.user, up.parent_id)
            if not acc.exists_active or not acc.can_write:
                raise ProblemError(403, "permission_denied", "Write permission to destination folder was revoked.")
            if up.status not in ("initiated", "uploading"):
                raise ProblemError(409, "invalid_upload_state", f"Upload cannot be completed from state '{up.status}'.")
            if up.durable_offset != up.declared_size:
                raise ProblemError(
                    409,
                    "incomplete_upload",
                    f"Upload has only received {up.durable_offset} of {up.declared_size} bytes.",
                )

            up.status = "completing"
            up.updated_at = now
            db.add(up)
            db.add(
                Job(
                    run_id=job_run_id,
                    kind="upload_finalize",
                    target_id=up.id,
                    status="queued",
                    created_at=now,
                    updated_at=now,
                )
            )

    background_tasks.add_task(
        finalize_upload_job,
        rt.session_factory,
        rt.settings,
        rt.upload_locks,
        upload_id=id,
        job_run_id=job_run_id,
        request_id=rid,
        logger=rt.logger,
    )

    status_url = f"/api/v1/uploads/{id}"
    response.headers["Location"] = status_url
    return UploadAcceptedResponse(
        upload_id=id,
        job_run_id=job_run_id,
        status="completing",
        status_url=status_url,
    )
