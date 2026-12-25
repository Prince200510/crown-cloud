"""Trash listing, restoration with destination/collision checks, and admin-only permanent purge."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import (
    AppRuntime,
    get_runtime,
    require_admin_fresh,
    require_auth,
    require_mutation_auth,
    require_objects_volume,
)
from app.api.errors import ProblemError, get_request_id
from app.api.schemas.models import (
    NodeSummary,
    PurgeAcceptedResponse,
    PurgeConfirmRequest,
    RestoreTrashRequest,
    TrashItem,
    TrashListResponse,
)
from app.db.engine import read_session, write_transaction
from app.db.models import Node, StorageObject, utc_now_iso
from app.db.repositories import decode_cursor, encode_cursor
from app.security.policy import (
    MASK_RW,
    can_access_trash_root,
    count_nested_grants_in_subtree,
    is_chain_active,
)
from app.security.sessions import AuthenticatedContext
from app.services.audit import record_audit_event
from app.services.jobs import execute_purge_job, queue_purge_subtree
from app.storage import local_drive
from app.storage.names import validate_and_normalize_name
from app.storage.volume import VolumeHealth

router = APIRouter(prefix="/trash", tags=["Recovery"])


@router.get("", response_model=TrashListResponse)
async def list_trash(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> TrashListResponse:
    if rt.settings.is_local_drive_mode:
        items, next_cur = local_drive.list_trash(rt.settings, ctx.user, cursor=cursor, limit=limit)
        return TrashListResponse(items=items, next_cursor=next_cur)
    if ctx.user.role != "admin" and ctx.user.capability_mask != MASK_RW:
        raise ProblemError(403, "permission_denied", "Read-write permission is required to view Trash.")

    start_idx = 0
    if cursor:
        try:
            start_idx = max(0, int(decode_cursor(cursor)["offset"]))
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc

    with read_session(rt.session_factory) as db:
        rows = db.execute(
            select(Node, StorageObject)
            .outerjoin(StorageObject, StorageObject.id == Node.object_id)
            .where(Node.state == "trashed")
            .order_by(Node.trashed_at.desc(), Node.id.desc())
        ).all()

        visible: list[TrashItem] = []
        for node, obj in rows:
            if not can_access_trash_root(db, ctx.user, node):
                continue
            nested_cnt = (
                count_nested_grants_in_subtree(db, node.id)
                if (ctx.user.role == "admin" and node.kind == "folder")
                else None
            )
            visible.append(
                TrashItem(
                    id=node.id,
                    parent_id=node.parent_id or "",
                    kind=node.kind,  # type: ignore[arg-type]
                    name=node.name,
                    byte_count=obj.byte_count if obj is not None else None,
                    trashed_at=node.trashed_at or "",
                    trashed_by_id=node.trashed_by or "",
                    nested_grants_count=nested_cnt,
                )
            )

        page = visible[start_idx : start_idx + limit]
        has_more = (start_idx + limit) < len(visible)
        next_cur = encode_cursor({"offset": start_idx + limit}) if has_more else None

    return TrashListResponse(items=page, next_cursor=next_cur)


@router.post("/{id}/restore", response_model=NodeSummary)
async def restore_trash_item(
    id: str,
    request: Request,
    body: RestoreTrashRequest | None = None,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> NodeSummary:
    if rt.settings.is_local_drive_mode:
        summary = local_drive.restore_trash_item(
            rt.settings, ctx.user, trash_id=id, new_name=body.new_name if body is not None else None
        )
        with write_transaction(rt.session_factory) as db:
            record_audit_event(
                db,
                action="node.restore",
                result="success",
                actor_id=ctx.user.id,
                target_type="node",
                target_id=summary.id,
                request_id=get_request_id(request),
                context={"local_drive": True},
                logger=rt.logger,
            )
        return summary
    if ctx.user.role != "admin" and ctx.user.capability_mask != MASK_RW:
        raise ProblemError(403, "permission_denied", "Read-write permission is required to restore items.")

    new_name_pair: tuple[str, str] | None = None
    if body is not None and body.new_name is not None:
        new_name_pair = validate_and_normalize_name(body.new_name)

    rid = get_request_id(request)
    now = utc_now_iso()

    with write_transaction(rt.session_factory) as db:
        row = db.execute(
            select(Node, StorageObject)
            .outerjoin(StorageObject, StorageObject.id == Node.object_id)
            .where(Node.id == id)
        ).first()
        if row is None:
            raise ProblemError(404, "not_found", "Resource not found.")
        node, obj = row
        if not can_access_trash_root(db, ctx.user, node):
            raise ProblemError(404, "not_found", "Resource not found.")
        if node.parent_id is None or not is_chain_active(db, node.parent_id):
            raise ProblemError(
                409,
                "parent_not_active",
                "Destination parent folder is trashed or inactive; restore the ancestor first.",
            )

        target_name = new_name_pair[0] if new_name_pair else node.name
        target_key = new_name_pair[1] if new_name_pair else node.name_key

        clash = db.execute(
            select(Node.id).where(
                Node.parent_id == node.parent_id,
                Node.name_key == target_key,
                Node.state.in_(("pending", "active")),
                Node.id != node.id,
            )
        ).first()
        if clash is not None:
            raise ProblemError(
                409,
                "name_conflict",
                "An item with that name already exists in the destination folder; supply new_name to restore.",
            )

        node.name = target_name
        node.name_key = target_key
        node.state = "active"
        node.trashed_at = None
        node.trashed_by = None
        node.revision += 1
        node.modified_at = now
        db.add(node)
        try:
            db.flush()
        except IntegrityError as exc:
            raise ProblemError(409, "name_conflict", "Name collision detected during restore.") from exc

        record_audit_event(
            db,
            action="node.restore",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=node.id,
            request_id=rid,
            context={"renamed": new_name_pair is not None},
            logger=rt.logger,
        )

    return NodeSummary(
        id=node.id,
        parent_id=node.parent_id,
        kind=node.kind,  # type: ignore[arg-type]
        name=node.name,
        revision=node.revision,
        effective_mask="RW",
        byte_count=obj.byte_count if obj is not None else None,
        detected_mime=obj.detected_mime if obj is not None else None,
        sha256=obj.sha256 if obj is not None else None,
        created_at=node.created_at,
        modified_at=node.modified_at,
    )


@router.delete("/{id}", response_model=PurgeAcceptedResponse, status_code=202)
async def purge_trash_item(
    id: str,
    body: PurgeConfirmRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_admin_fresh),
    _vol: VolumeHealth = Depends(require_objects_volume),
) -> PurgeAcceptedResponse:
    rid = get_request_id(request)
    if rt.settings.is_local_drive_mode:
        local_drive.purge_trash_item(rt.settings, trash_id=id, confirm_name=body.confirm_name)
        with write_transaction(rt.session_factory) as db:
            record_audit_event(
                db,
                action="node.purge",
                result="success",
                actor_id=ctx.user.id,
                target_type="node",
                target_id=id,
                request_id=rid,
                context={"local_drive": True},
                logger=rt.logger,
            )
        return PurgeAcceptedResponse(job_run_id=rid, node_id=id, status="queued")
    with write_transaction(rt.session_factory) as db:
        node = db.execute(select(Node).where(Node.id == id, Node.state == "trashed")).scalar_one_or_none()
        if node is None:
            raise ProblemError(404, "not_found", "Trashed item not found.")
        if body.confirm_name != node.name:
            raise ProblemError(
                422,
                "confirmation_mismatch",
                "Confirmation name does not match the trashed item name.",
                errors=[{"field": "confirm_name", "code": "mismatch", "message": "Must match exact item name."}],
            )
        try:
            job_run_id, op_id, node_ids, object_ids = queue_purge_subtree(
                db,
                root_node=node,
                actor_id=ctx.user.id,
                request_id=rid,
                logger=rt.logger,
            )
        except RuntimeError as exc:
            if str(exc) == "purge_blocked_by_backup":
                raise ProblemError(
                    409,
                    "backup_in_progress",
                    "Permanent purge is blocked while a verified backup snapshot is pinning objects.",
                ) from exc
            raise

    background_tasks.add_task(
        execute_purge_job,
        rt.session_factory,
        rt.settings,
        job_run_id=job_run_id,
        op_id=op_id,
        node_ids_bottom_up=node_ids,
        object_ids=object_ids,
        actor_id=ctx.user.id,
        request_id=rid,
        logger=rt.logger,
    )
    return PurgeAcceptedResponse(job_run_id=job_run_id, node_id=id, status="queued")
