from __future__ import annotations
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select, text
from app.api.dependencies import (
    AppRuntime,
    get_runtime,
    require_admin,
    require_admin_mutation,
    require_auth,
    require_heartbeat_auth,
)
from app.api.errors import ProblemError
from app.api.routes.uploads import to_upload_status
from app.api.schemas.models import (
    ActivityItem,
    AdminBackupsResponse,
    AdminDeviceResponse,
    AdminJobsResponse,
    AdminLogsResponse,
    BackupRunItem,
    DashboardResponse,
    HeartbeatResponse,
    JobItem,
    NodeSummary,
    PhysicalVolumeMetrics,
    StorageResponse,
    StoreCheckResponse,
)
from app.db.engine import read_session
from app.db.models import (
    AuditEvent,
    BackupRun,
    Job,
    Node,
    StorageObject,
    Upload,
    User,
    parse_utc_iso,
    utc_now_iso,
)
from app.db.repositories import decode_cursor, encode_cursor
from app.security.policy import MASK_R, MASK_RW, list_readable_folder_ids, resolve_node_access
from app.security.sessions import AuthenticatedContext
from app.services.metrics import collect_admin_device_metrics, get_physical_volume_metrics, get_wal_size_bytes
from app.storage import local_drive
from app.storage.transfers import ACTIVE_UPLOAD_STATUSES
from app.storage.volume import check_volume_health

router = APIRouter(tags=["Operations"])


def _compute_storage_response(db, rt: AppRuntime, user: User) -> StorageResponse:
    physical_dict = get_physical_volume_metrics(rt.settings) if user.role == "admin" else None
    physical = PhysicalVolumeMetrics(**physical_dict) if physical_dict else None

    if rt.settings.is_local_drive_mode:
        pending_bytes = sum(
            u.declared_size - u.durable_offset for u in local_drive.list_active_uploads(rt.settings, user)
        )
        return StorageResponse(
            physical=physical,
            logical_used_bytes=physical.used_bytes if physical else 0,
            pending_reserved_bytes=pending_bytes,
            quota_bytes=user.quota_bytes,
            accessible_file_count=None,
            accessible_folder_count=None,
        )

    if user.role == "admin":
        logical_bytes = int(
            db.execute(
                select(func.coalesce(func.sum(StorageObject.byte_count), 0))
                .join(Node, Node.object_id == StorageObject.id)
                .where(Node.state.in_(("active", "trashed")), StorageObject.state == "ready")
            ).scalar_one()
        )
        pending_bytes = int(
            db.execute(
                select(func.coalesce(func.sum(Upload.declared_size), 0)).where(
                    Upload.status.in_(ACTIVE_UPLOAD_STATUSES)
                )
            ).scalar_one()
        )
        file_cnt = int(
            db.execute(select(func.count()).select_from(Node).where(Node.kind == "file", Node.state == "active")).scalar_one()
        )
        folder_cnt = int(
            db.execute(
                select(func.count())
                .select_from(Node)
                .where(Node.kind == "folder", Node.state == "active", Node.parent_id.is_not(None))
            ).scalar_one()
        )
        return StorageResponse(
            physical=physical,
            logical_used_bytes=logical_bytes,
            pending_reserved_bytes=pending_bytes,
            quota_bytes=user.quota_bytes,
            accessible_file_count=file_cnt,
            accessible_folder_count=folder_cnt,
        )

    # Regular user: never expose physical host capacity or hidden folder counts
    pending_bytes = int(
        db.execute(
            select(func.coalesce(func.sum(Upload.declared_size), 0)).where(
                Upload.owner_id == user.id,
                Upload.status.in_(ACTIVE_UPLOAD_STATUSES),
            )
        ).scalar_one()
    )

    if (user.capability_mask & MASK_R) == 0:
        # W-only blind uploader: own uploaded bytes & quota only; zero directory counts!
        own_bytes = int(
            db.execute(
                select(func.coalesce(func.sum(StorageObject.byte_count), 0))
                .join(Node, Node.object_id == StorageObject.id)
                .where(Node.creator_id == user.id, Node.state.in_(("active", "trashed")), StorageObject.state == "ready")
            ).scalar_one()
        )
        return StorageResponse(
            physical=None,
            logical_used_bytes=own_bytes,
            pending_reserved_bytes=pending_bytes,
            quota_bytes=user.quota_bytes,
            accessible_file_count=None,
            accessible_folder_count=None,
        )

    readable_folders = list_readable_folder_ids(db, user)
    if not readable_folders:
        return StorageResponse(
            physical=None,
            logical_used_bytes=0,
            pending_reserved_bytes=pending_bytes,
            quota_bytes=user.quota_bytes,
            accessible_file_count=0,
            accessible_folder_count=0,
        )

    logical_bytes = int(
        db.execute(
            select(func.coalesce(func.sum(StorageObject.byte_count), 0))
            .join(Node, Node.object_id == StorageObject.id)
            .where(Node.parent_id.in_(readable_folders), Node.state == "active", StorageObject.state == "ready")
        ).scalar_one()
    )
    file_cnt = int(
        db.execute(
            select(func.count())
            .select_from(Node)
            .where(Node.kind == "file", Node.state == "active", Node.parent_id.in_(readable_folders))
        ).scalar_one()
    )
    return StorageResponse(
        physical=None,
        logical_used_bytes=logical_bytes,
        pending_reserved_bytes=pending_bytes,
        quota_bytes=user.quota_bytes,
        accessible_file_count=file_cnt,
        accessible_folder_count=len(readable_folders),
    )


@router.get("/storage", response_model=StorageResponse)
async def get_storage_summary(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> StorageResponse:
    with read_session(rt.session_factory) as db:
        return _compute_storage_response(db, rt, ctx.user)


@router.get("/dashboard", response_model=DashboardResponse)
async def get_dashboard(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> DashboardResponse:
    with read_session(rt.session_factory) as db:
        storage = _compute_storage_response(db, rt, ctx.user)

        recent_files: list[NodeSummary] = []
        if rt.settings.is_local_drive_mode:
            if ctx.user.role == "admin" or (ctx.user.capability_mask & MASK_R) != 0:
                recent_files, _ = local_drive.list_recent_files(rt.settings, ctx.user, limit=10)
        elif ctx.user.role == "admin" or (ctx.user.capability_mask & MASK_R) != 0:
            readable = list_readable_folder_ids(db, ctx.user)
            if readable:
                rows = db.execute(
                    select(Node, StorageObject)
                    .join(StorageObject, StorageObject.id == Node.object_id)
                    .where(
                        Node.kind == "file",
                        Node.state == "active",
                        Node.parent_id.in_(readable),
                        StorageObject.state == "ready",
                    )
                    .order_by(Node.modified_at.desc())
                    .limit(10)
                ).all()
                for n, o in rows:
                    acc = resolve_node_access(db, ctx.user, n)
                    if acc.exists_active and acc.can_read:
                        recent_files.append(
                            NodeSummary(
                                id=n.id,
                                parent_id=n.parent_id,
                                kind="file",
                                name=n.name,
                                revision=n.revision,
                                effective_mask="RW" if acc.effective_mask == MASK_RW else "R",
                                byte_count=o.byte_count,
                                detected_mime=o.detected_mime,
                                sha256=o.sha256,
                                created_at=n.created_at,
                                modified_at=n.modified_at,
                            )
                        )

        ev_stmt = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(10)
        if ctx.user.role != "admin":
            ev_stmt = ev_stmt.where(AuditEvent.actor_id == ctx.user.id)
        ev_rows = db.execute(ev_stmt).scalars().all()
        recent_activity = [
            ActivityItem(
                id=e.id,
                actor_id=e.actor_id,
                target_type=e.target_type,
                target_id=e.target_id,
                action=e.action,
                result=e.result,  # type: ignore[arg-type]
                bytes=e.bytes,
                occurred_at=e.occurred_at,
                context=json.loads(e.context_json) if (ctx.user.role == "admin" and e.context_json) else None,
            )
            for e in ev_rows
        ]

        if rt.settings.is_local_drive_mode:
            active_uploads = local_drive.list_active_uploads(rt.settings, ctx.user)
        else:
            up_stmt = select(Upload).where(Upload.status.in_(ACTIVE_UPLOAD_STATUSES)).order_by(Upload.updated_at.desc()).limit(20)
            if ctx.user.role != "admin":
                up_stmt = up_stmt.where(Upload.owner_id == ctx.user.id)
            active_uploads = [to_upload_status(u) for u in db.execute(up_stmt).scalars().all()]

    return DashboardResponse(
        storage=storage,
        recent_files=recent_files,
        recent_activity=recent_activity,
        active_uploads=active_uploads,
    )


@router.get("/heartbeat", response_model=HeartbeatResponse)
async def get_heartbeat(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_heartbeat_auth),
) -> HeartbeatResponse:
    """Authenticated liveness probe. Explicitly does NOT extend session idle timeout."""
    health = check_volume_health(rt.settings, rt.store_uuid)
    if not health.state_ok:
        raise ProblemError(503, "service_unavailable", "Service is temporarily unavailable.")
    if not health.objects_ok:
        raise ProblemError(503, "storage_unavailable", "Storage volume is currently unavailable.")
    return HeartbeatResponse(
        status="connected",
        server_time=utc_now_iso(),
        state_db="ok",
        objects_volume="ok",
        idle_expires_at=ctx.session.idle_expires_at,
    )


@router.get("/admin/device", response_model=AdminDeviceResponse)
async def get_admin_device(
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> AdminDeviceResponse:
    data = await collect_admin_device_metrics(rt.settings, rt.transfer_counters)
    return AdminDeviceResponse(**data)


@router.get("/admin/backups", response_model=AdminBackupsResponse)
async def list_admin_backups(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> AdminBackupsResponse:
    start_idx = 0
    if cursor:
        try:
            start_idx = max(0, int(decode_cursor(cursor)["offset"]))
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc

    with read_session(rt.session_factory) as db:
        last_verified = db.execute(
            select(BackupRun.completed_at)
            .where(BackupRun.status == "verified", BackupRun.completed_at.is_not(None))
            .order_by(BackupRun.completed_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        rows = (
            db.execute(
                select(BackupRun).order_by(BackupRun.started_at.desc()).offset(start_idx).limit(limit + 1)
            )
            .scalars()
            .all()
        )
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cur = encode_cursor({"offset": start_idx + limit}) if has_more else None

    age_sec: int | None = None
    if last_verified:
        age_sec = max(0, int((datetime.now(UTC) - parse_utc_iso(last_verified)).total_seconds()))

    return AdminBackupsResponse(
        last_verified_at=last_verified,
        backup_age_seconds=age_sec,
        items=[
            BackupRunItem(
                run_id=b.run_id,
                retention_tier=b.retention_tier,  # type: ignore[arg-type]
                status=b.status,  # type: ignore[arg-type]
                snapshot_id=b.snapshot_id,
                object_count=b.object_count,
                total_bytes=b.total_bytes,
                sqlite_integrity_ok=bool(b.sqlite_integrity_ok) if b.sqlite_integrity_ok is not None else None,
                sqlite_fk_ok=bool(b.sqlite_fk_ok) if b.sqlite_fk_ok is not None else None,
                manifest_verified=bool(b.manifest_verified) if b.manifest_verified is not None else None,
                started_at=b.started_at,
                completed_at=b.completed_at,
                error_code=b.error_code,
            )
            for b in page
        ],
        next_cursor=next_cur,
    )


@router.get("/admin/jobs", response_model=AdminJobsResponse)
async def list_admin_jobs(
    status: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> AdminJobsResponse:
    start_idx = 0
    if cursor:
        try:
            start_idx = max(0, int(decode_cursor(cursor)["offset"]))
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc

    with read_session(rt.session_factory) as db:
        nr_cnt = int(
            db.execute(select(func.count()).select_from(Job).where(Job.status == "needs_review")).scalar_one()
        )
        stmt = select(Job)
        if status:
            stmt = stmt.where(Job.status == status)
        rows = (
            db.execute(stmt.order_by(Job.created_at.desc()).offset(start_idx).limit(limit + 1))
            .scalars()
            .all()
        )
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cur = encode_cursor({"offset": start_idx + limit}) if has_more else None

    return AdminJobsResponse(
        needs_review_count=nr_cnt,
        items=[
            JobItem(
                run_id=j.run_id,
                kind=j.kind,
                target_id=j.target_id,
                status=j.status,  
                attempt=j.attempt,
                heartbeat_at=j.heartbeat_at,
                started_at=j.started_at,
                finished_at=j.finished_at,
                error_code=j.error_code,
            )
            for j in page
        ],
        next_cursor=next_cur,
    )


@router.get("/admin/logs", response_model=AdminLogsResponse)
async def get_admin_logs(
    source: Literal["api", "caddy", "audit"] = Query(default="api"),
    lines: int = Query(default=120, ge=10, le=500),
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> AdminLogsResponse:
    logs_root = rt.settings.cc_log_dir.parent
    if source == "api":
        log_path = logs_root / "services" / "CrownCloud.err.log"
    elif source == "caddy":
        log_path = logs_root / "caddy" / "CrownCloudCaddy.err.log"
    else:
        log_path = rt.settings.cc_log_dir / "crowncloud.jsonl"

    if not log_path.is_file():
        return AdminLogsResponse(source=source, lines=[], file_size_bytes=0)

    try:
        size = int(log_path.stat().st_size)
        read_bytes = min(size, 256 * 1024)
        with open(log_path, "rb") as fh:
            if size > read_bytes:
                fh.seek(size - read_bytes)
            chunk = fh.read(read_bytes).decode("utf-8", errors="replace")
        tail = [ln for ln in chunk.splitlines() if ln.strip()][-lines:]
        return AdminLogsResponse(source=source, lines=tail, file_size_bytes=size)
    except OSError:
        return AdminLogsResponse(source=source, lines=["Unable to read log file with current permissions."], file_size_bytes=0)


@router.post("/admin/check-store", response_model=StoreCheckResponse)
async def run_admin_store_check(
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin_mutation),
) -> StoreCheckResponse:
    health = check_volume_health(rt.settings, rt.store_uuid, check_objects=True)
    with read_session(rt.session_factory) as db:
        quick = str(db.execute(text("PRAGMA quick_check")).scalar_one_or_none() or "unknown")
    ok = bool(health.state_ok and health.objects_ok and quick.lower() == "ok")
    return StoreCheckResponse(
        ok=ok,
        sqlite_integrity=quick,
        state_ok=health.state_ok,
        objects_ok=health.objects_ok,
        filesystem=health.filesystem,
        wal_size_bytes=get_wal_size_bytes(rt.settings.db_path),
        checked_at=utc_now_iso(),
    )


@router.get("/admin/openapi.json", include_in_schema=False)
async def get_admin_openapi(
    request: Request,
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> dict:
    return request.app.openapi()
