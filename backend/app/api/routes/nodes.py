"""Browse, search, recent files, folder creation (incl. blind W-only), rename, and soft-trash routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import (
    AppRuntime,
    get_runtime,
    require_auth,
    require_mutation_auth,
)
from app.api.errors import ProblemError, get_request_id
from app.api.schemas.models import (
    BreadcrumbItem,
    BulkNodeIdsRequest,
    BulkNodesResponse,
    BulkTransferRequest,
    CreateFolderRequest,
    CreateFolderResponse,
    NodeDetailResponse,
    NodeListResponse,
    NodeSummary,
    RecentListResponse,
    RenameNodeRequest,
    RootEntry,
    RootsResponse,
)
from app.db.engine import read_session, write_transaction
from app.db.models import Node, StorageObject, utc_now_iso
from app.db.repositories import decode_cursor, encode_cursor, get_root_node
from app.security.policy import (
    MASK_R,
    MASK_RW,
    folder_has_any_grant,
    folder_has_pending_or_purging_descendants,
    folder_has_protected_descendants,
    get_trimmed_breadcrumbs,
    list_readable_folder_ids,
    list_user_roots,
    resolve_folder_access,
    resolve_node_access,
)
from app.security.sessions import AuthenticatedContext
from app.services.audit import record_audit_event
from app.storage import local_drive
from app.storage.names import apply_blind_suffix, validate_and_normalize_name

router = APIRouter(tags=["Browse"])

MAX_DEPTH = 64


def _node_etag(revision: int) -> str:
    return f'"rev-{revision}"'


def _parse_if_match_revision(header_val: str | None) -> int:
    if not header_val:
        raise ProblemError(412, "revision_mismatch", "If-Match revision header is required.")
    cleaned = header_val.strip().strip('"')
    if cleaned.startswith("rev-"):
        cleaned = cleaned[4:]
    if not cleaned.isdigit():
        raise ProblemError(412, "revision_mismatch", "Malformed If-Match revision header.")
    return int(cleaned)


def _to_node_summary(node: Node, obj: StorageObject | None, eff_mask: int) -> NodeSummary:
    return NodeSummary(
        id=node.id,
        parent_id=node.parent_id,
        kind=node.kind,  # type: ignore[arg-type]
        name=node.name,
        revision=node.revision,
        effective_mask="RW" if eff_mask == MASK_RW else "R",
        byte_count=obj.byte_count if obj is not None else None,
        detected_mime=obj.detected_mime if obj is not None else None,
        sha256=obj.sha256 if obj is not None else None,
        created_at=node.created_at,
        modified_at=node.modified_at,
    )


@router.get("/roots", response_model=RootsResponse)
async def list_roots(
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> RootsResponse:
    if rt.settings.is_local_drive_mode:
        personal, shared = local_drive.list_roots(rt.settings, ctx.user)
        return RootsResponse(personal=personal, shared=shared)
    with read_session(rt.session_factory) as db:
        personal, shared = list_user_roots(db, ctx.user)
    return RootsResponse(
        personal=[RootEntry(**item) for item in personal],
        shared=[RootEntry(**item) for item in shared],
    )


@router.get("/nodes", response_model=NodeListResponse)
async def list_nodes(
    parent: str | None = Query(default=None),
    q: str | None = Query(default=None, min_length=1, max_length=128),
    sort: str = Query(
        default="name_asc",
        pattern=r"^(name_asc|name_desc|modified_desc|modified_asc|size_desc|size_asc)$",
    ),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> NodeListResponse:
    if not parent and not q:
        raise ProblemError(422, "validation_error", "Either 'parent' or search query 'q' is required.")

    if rt.settings.is_local_drive_mode:
        crumbs, items, next_cur = local_drive.list_nodes(
            rt.settings, ctx.user, parent=parent, q=q, sort=sort, cursor=cursor, limit=limit
        )
        return NodeListResponse(breadcrumbs=crumbs, items=items, next_cursor=next_cur)

    start_idx = 0
    if cursor:
        try:
            start_idx = max(0, int(decode_cursor(cursor)["offset"]))
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc

    with read_session(rt.session_factory) as db:
        breadcrumbs: list[BreadcrumbItem] = []
        authorized_entries: list[tuple[Node, StorageObject | None, int]] = []

        if parent and not q:
            parent_node = db.execute(select(Node).where(Node.id == parent, Node.kind == "folder")).scalar_one_or_none()
            if parent_node is None:
                raise ProblemError(404, "not_found", "Resource not found.")
            acc = resolve_folder_access(db, ctx.user, parent_node.id)
            if not acc.exists_active:
                raise ProblemError(404, "not_found", "Resource not found.")
            if not acc.can_read:
                # Only explicit W grant root returns 403; any other non-readable ID returns indistinguishable 404
                if acc.is_explicit_grant_root and acc.can_write:
                    raise ProblemError(403, "read_required", "Read permission is required to list this folder.")
                raise ProblemError(404, "not_found", "Resource not found.")

            breadcrumbs = [BreadcrumbItem(**c) for c in get_trimmed_breadcrumbs(db, ctx.user, parent_node)]
            rows = db.execute(
                select(Node, StorageObject)
                .outerjoin(StorageObject, StorageObject.id == Node.object_id)
                .where(Node.parent_id == parent_node.id, Node.state == "active")
            ).all()

            for child, obj in rows:
                c_acc = resolve_node_access(db, ctx.user, child)
                if c_acc.exists_active and c_acc.can_read:
                    authorized_entries.append((child, obj, c_acc.effective_mask))
        else:
            # Authorized search (applied strictly BEFORE pagination!)
            if ctx.user.role != "admin" and (ctx.user.capability_mask & MASK_R) == 0:
                raise ProblemError(403, "read_required", "Read permission is required to search.")
            readable_folders = list_readable_folder_ids(db, ctx.user)
            if parent:
                if parent not in readable_folders and ctx.user.role != "admin":
                    raise ProblemError(404, "not_found", "Resource not found.")
                # Narrow readable folders to parent + readable descendants
                target_parent = db.execute(select(Node).where(Node.id == parent, Node.kind == "folder")).scalar_one_or_none()
                if target_parent is None:
                    raise ProblemError(404, "not_found", "Resource not found.")
                breadcrumbs = [BreadcrumbItem(**c) for c in get_trimmed_breadcrumbs(db, ctx.user, target_parent)]
                scope_ids = {parent}
                # BFS down active readable children
                frontier = [parent]
                while frontier:
                    sub_ids = db.execute(
                        select(Node.id).where(Node.parent_id.in_(frontier), Node.kind == "folder", Node.state == "active")
                    ).scalars().all()
                    nxt = [sid for sid in sub_ids if sid in readable_folders and sid not in scope_ids]
                    scope_ids.update(nxt)
                    frontier = nxt
                readable_folders = scope_ids

            if readable_folders:
                needle = (q or "").strip().casefold()
                rows = db.execute(
                    select(Node, StorageObject)
                    .outerjoin(StorageObject, StorageObject.id == Node.object_id)
                    .where(
                        Node.state == "active",
                        Node.parent_id.in_(readable_folders),
                        Node.name_key.contains(needle),
                    )
                ).all()
                for child, obj in rows:
                    c_acc = resolve_node_access(db, ctx.user, child)
                    if c_acc.exists_active and c_acc.can_read:
                        authorized_entries.append((child, obj, c_acc.effective_mask))

        # Apply allowlisted sort (folders first for name sort)
        if sort == "name_asc":
            authorized_entries.sort(key=lambda t: (0 if t[0].kind == "folder" else 1, t[0].name_key, t[0].id))
        elif sort == "name_desc":
            authorized_entries.sort(key=lambda t: (0 if t[0].kind == "folder" else 1, t[0].name_key, t[0].id), reverse=True)
        elif sort == "modified_desc":
            authorized_entries.sort(key=lambda t: (t[0].modified_at, t[0].id), reverse=True)
        elif sort == "modified_asc":
            authorized_entries.sort(key=lambda t: (t[0].modified_at, t[0].id))
        elif sort == "size_desc":
            authorized_entries.sort(key=lambda t: ((t[1].byte_count if t[1] else -1), t[0].name_key), reverse=True)
        elif sort == "size_asc":
            authorized_entries.sort(key=lambda t: ((t[1].byte_count if t[1] else -1), t[0].name_key))

        page = authorized_entries[start_idx : start_idx + limit]
        has_more = (start_idx + limit) < len(authorized_entries)
        next_cur = encode_cursor({"offset": start_idx + limit}) if has_more else None

    return NodeListResponse(
        breadcrumbs=breadcrumbs,
        items=[_to_node_summary(n, o, m) for n, o, m in page],
        next_cursor=next_cur,
    )


@router.get("/nodes/{id}", response_model=NodeDetailResponse)
async def get_node(
    id: str,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> NodeDetailResponse:
    if rt.settings.is_local_drive_mode:
        summary, crumbs = local_drive.get_node_detail(rt.settings, ctx.user, id)
        response.headers["ETag"] = _node_etag(summary.revision)
        return NodeDetailResponse(node=summary, breadcrumbs=crumbs)
    with read_session(rt.session_factory) as db:
        row = db.execute(
            select(Node, StorageObject)
            .outerjoin(StorageObject, StorageObject.id == Node.object_id)
            .where(Node.id == id)
        ).first()
        if row is None:
            raise ProblemError(404, "not_found", "Resource not found.")
        node, obj = row
        acc = resolve_node_access(db, ctx.user, node)
        if not acc.exists_active or not acc.can_read:
            raise ProblemError(404, "not_found", "Resource not found.")
        crumbs = [BreadcrumbItem(**c) for c in get_trimmed_breadcrumbs(db, ctx.user, node)]
        summary = _to_node_summary(node, obj, acc.effective_mask)
    response.headers["ETag"] = _node_etag(summary.revision)
    return NodeDetailResponse(node=summary, breadcrumbs=crumbs)


@router.get("/recent", response_model=RecentListResponse)
async def list_recent_files(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> RecentListResponse:
    if rt.settings.is_local_drive_mode:
        items, next_cur = local_drive.list_recent_files(rt.settings, ctx.user, cursor=cursor, limit=limit)
        return RecentListResponse(items=items, next_cursor=next_cur)
    if ctx.user.role != "admin" and (ctx.user.capability_mask & MASK_R) == 0:
        raise ProblemError(403, "read_required", "Read permission is required to view recent files.")

    start_idx = 0
    if cursor:
        try:
            start_idx = max(0, int(decode_cursor(cursor)["offset"]))
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc

    with read_session(rt.session_factory) as db:
        readable = list_readable_folder_ids(db, ctx.user)
        if not readable:
            return RecentListResponse(items=[], next_cursor=None)
        rows = db.execute(
            select(Node, StorageObject)
            .join(StorageObject, StorageObject.id == Node.object_id)
            .where(
                Node.kind == "file",
                Node.state == "active",
                Node.parent_id.in_(readable),
                StorageObject.state == "ready",
            )
            .order_by(Node.modified_at.desc(), Node.id.desc())
        ).all()

        authorized: list[tuple[Node, StorageObject, int]] = []
        for n, o in rows:
            acc = resolve_node_access(db, ctx.user, n)
            if acc.exists_active and acc.can_read:
                authorized.append((n, o, acc.effective_mask))

        page = authorized[start_idx : start_idx + limit]
        has_more = (start_idx + limit) < len(authorized)
        next_cur = encode_cursor({"offset": start_idx + limit}) if has_more else None

    return RecentListResponse(
        items=[_to_node_summary(n, o, m) for n, o, m in page],
        next_cursor=next_cur,
    )


@router.post("/folders", response_model=CreateFolderResponse, status_code=201)
async def create_folder(
    body: CreateFolderRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> CreateFolderResponse:
    if rt.settings.is_local_drive_mode:
        res = local_drive.create_folder(rt.settings, ctx.user, parent_id=body.parent_id, name=body.name)
        with write_transaction(rt.session_factory) as db:
            record_audit_event(
                db,
                action="node.create_folder",
                result="success",
                actor_id=ctx.user.id,
                target_type="node",
                target_id=res.id,
                request_id=get_request_id(request),
                context={"parent_id": res.parent_id, "local_drive": True},
                logger=rt.logger,
            )
        return res
    base_name, base_key = validate_and_normalize_name(body.name)
    rid = get_request_id(request)
    now = utc_now_iso()

    with write_transaction(rt.session_factory) as db:
        # Allow admin to pass synthetic root or explicit folder_id
        parent_id = body.parent_id
        if parent_id == "root" and ctx.user.role == "admin":
            parent_node = get_root_node(db)
        else:
            parent_node = db.execute(
                select(Node).where(Node.id == parent_id, Node.kind == "folder")
            ).scalar_one_or_none()
        if parent_node is None:
            raise ProblemError(404, "not_found", "Resource not found.")

        acc = resolve_folder_access(db, ctx.user, parent_node.id)
        if not acc.exists_active:
            raise ProblemError(404, "not_found", "Resource not found.")
        if not acc.can_write:
            if acc.can_read:
                raise ProblemError(403, "permission_denied", "Write permission is required to create folders here.")
            raise ProblemError(404, "not_found", "Resource not found.")
        if parent_node.depth >= MAX_DEPTH:
            raise ProblemError(422, "max_depth_exceeded", "Maximum folder nesting depth reached.")

        is_blind = acc.is_blind_write
        created: Node | None = None

        if is_blind:
            # Generate random suffix BEFORE reserving name so W-only users never see 409 collision probes
            for _ in range(5):
                cand_name, cand_key = apply_blind_suffix(base_name, is_file=False)
                exists = db.execute(
                    select(Node.id).where(
                        Node.parent_id == parent_node.id,
                        Node.name_key == cand_key,
                        Node.state.in_(("pending", "active")),
                    )
                ).first()
                if exists is None:
                    created = Node(
                        id=str(uuid.uuid4()),
                        parent_id=parent_node.id,
                        kind="folder",
                        name=cand_name,
                        name_key=cand_key,
                        creator_id=ctx.user.id,
                        object_id=None,
                        state="active",
                        revision=1,
                        depth=parent_node.depth + 1,
                        created_at=now,
                        modified_at=now,
                    )
                    db.add(created)
                    break
            if created is None:
                raise ProblemError(503, "service_unavailable", "Unable to reserve unique folder name.")
        else:
            exists = db.execute(
                select(Node.id).where(
                    Node.parent_id == parent_node.id,
                    Node.name_key == base_key,
                    Node.state.in_(("pending", "active")),
                )
            ).first()
            if exists is not None:
                raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.")
            created = Node(
                id=str(uuid.uuid4()),
                parent_id=parent_node.id,
                kind="folder",
                name=base_name,
                name_key=base_key,
                creator_id=ctx.user.id,
                object_id=None,
                state="active",
                revision=1,
                depth=parent_node.depth + 1,
                created_at=now,
                modified_at=now,
            )
            db.add(created)

        try:
            db.flush()
        except IntegrityError as exc:
            raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.") from exc

        record_audit_event(
            db,
            action="node.create_folder",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=created.id,
            request_id=rid,
            context={"parent_id": parent_node.id, "blind_submission": is_blind},
            logger=rt.logger,
        )

    return CreateFolderResponse(
        id=created.id,
        parent_id=created.parent_id or parent_node.id,
        name=created.name,
        blind_submission=is_blind,
        revision=None if is_blind else created.revision,
        created_at=created.created_at,
    )


@router.patch("/nodes/{id}", response_model=NodeSummary)
async def rename_node(
    id: str,
    body: RenameNodeRequest,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> NodeSummary:
    expected_rev = _parse_if_match_revision(if_match)
    if rt.settings.is_local_drive_mode:
        summary = local_drive.rename_node(
            rt.settings, ctx.user, node_id=id, new_name=body.name, expected_rev=expected_rev
        )
        with write_transaction(rt.session_factory) as db:
            record_audit_event(
                db,
                action="node.rename",
                result="success",
                actor_id=ctx.user.id,
                target_type="node",
                target_id=summary.id,
                request_id=get_request_id(request),
                context={"revision": summary.revision, "local_drive": True},
                logger=rt.logger,
            )
        response.headers["ETag"] = _node_etag(summary.revision)
        return summary
    new_name, new_key = validate_and_normalize_name(body.name)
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
        if node.parent_id is None:
            raise ProblemError(403, "root_immutable", "Root folder cannot be renamed.")

        acc = resolve_node_access(db, ctx.user, node)
        if not acc.exists_active or not acc.can_read:
            raise ProblemError(404, "not_found", "Resource not found.")
        if not acc.can_modify:
            raise ProblemError(403, "permission_denied", "Read-write permission is required to rename items.")

        if ctx.user.role != "admin" and node.kind == "folder":
            if folder_has_any_grant(db, node.id):
                raise ProblemError(403, "grant_root_protected", "Grant root folders cannot be modified by non-administrators.")
            if folder_has_protected_descendants(db, node.id):
                raise ProblemError(
                    403,
                    "protected_subtree",
                    "This folder cannot be modified because it is protected or contains protected items.",
                )

        if node.revision != expected_rev:
            raise ProblemError(412, "revision_mismatch", "The item was modified by another request. Refresh and retry.")

        if new_key != node.name_key:
            collision = db.execute(
                select(Node.id).where(
                    Node.parent_id == node.parent_id,
                    Node.name_key == new_key,
                    Node.state.in_(("pending", "active")),
                    Node.id != node.id,
                )
            ).first()
            if collision is not None:
                raise ProblemError(409, "name_conflict", "An item with that name already exists in the destination folder.")

        node.name = new_name
        node.name_key = new_key
        node.revision += 1
        node.modified_at = now
        db.add(node)
        db.flush()

        record_audit_event(
            db,
            action="node.rename",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=node.id,
            request_id=rid,
            context={"revision": node.revision},
            logger=rt.logger,
        )
        summary = _to_node_summary(node, obj, acc.effective_mask)

    response.headers["ETag"] = _node_etag(summary.revision)
    return summary


@router.delete("/nodes/{id}", status_code=204)
async def trash_node(
    id: str,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> Response:
    rid = get_request_id(request)
    if rt.settings.is_local_drive_mode:
        local_drive.trash_node(rt.settings, ctx.user, node_id=id)
        with write_transaction(rt.session_factory) as db:
            record_audit_event(
                db,
                action="node.trash",
                result="success",
                actor_id=ctx.user.id,
                target_type="node",
                target_id=id,
                request_id=rid,
                context={"local_drive": True},
                logger=rt.logger,
            )
        response.status_code = 204
        return response
    now = utc_now_iso()

    with write_transaction(rt.session_factory) as db:
        node = db.execute(select(Node).where(Node.id == id)).scalar_one_or_none()
        if node is None:
            raise ProblemError(404, "not_found", "Resource not found.")
        if node.parent_id is None:
            raise ProblemError(403, "root_immutable", "Root folder cannot be trashed.")

        acc = resolve_node_access(db, ctx.user, node)
        if not acc.exists_active or not acc.can_read:
            raise ProblemError(404, "not_found", "Resource not found.")
        if not acc.can_modify:
            raise ProblemError(403, "permission_denied", "Read-write permission is required to trash items.")

        if node.kind == "folder":
            if ctx.user.role != "admin":
                if folder_has_any_grant(db, node.id):
                    raise ProblemError(
                        403, "grant_root_protected", "Grant root folders cannot be modified by non-administrators."
                    )
                if folder_has_protected_descendants(db, node.id):
                    raise ProblemError(
                        403,
                        "protected_subtree",
                        "This folder cannot be modified because it is protected or contains protected items.",
                    )
            else:
                if folder_has_pending_or_purging_descendants(db, node.id):
                    raise ProblemError(409, "active_transfer_in_subtree", "Cannot trash folder with in-flight uploads or purges.")

        node.state = "trashed"
        node.trashed_at = now
        node.trashed_by = ctx.user.id
        node.revision += 1
        node.modified_at = now
        db.add(node)
        record_audit_event(
            db,
            action="node.trash",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=node.id,
            request_id=rid,
            context={"kind": node.kind},
            logger=rt.logger,
        )

    response.status_code = 204
    return response


@router.post("/nodes/move", response_model=BulkNodesResponse)
async def move_nodes_bulk(
    body: BulkTransferRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> BulkNodesResponse:
    if not rt.settings.is_local_drive_mode:
        raise ProblemError(400, "unsupported_mode", "Move is supported in Live Local Drive mode.")
    moved = local_drive.move_nodes(
        rt.settings,
        ctx.user,
        node_ids=body.node_ids,
        destination_parent_id=body.destination_parent_id,
    )
    with write_transaction(rt.session_factory) as db:
        record_audit_event(
            db,
            action="node.move",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=body.destination_parent_id,
            request_id=get_request_id(request),
            context={"count": len(moved)},
            logger=rt.logger,
        )
    return BulkNodesResponse(items=moved)


@router.post("/nodes/copy", response_model=BulkNodesResponse)
async def copy_nodes_bulk(
    body: BulkTransferRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> BulkNodesResponse:
    if not rt.settings.is_local_drive_mode:
        raise ProblemError(400, "unsupported_mode", "Copy is supported in Live Local Drive mode.")
    copied = local_drive.copy_nodes(
        rt.settings,
        ctx.user,
        node_ids=body.node_ids,
        destination_parent_id=body.destination_parent_id,
    )
    with write_transaction(rt.session_factory) as db:
        record_audit_event(
            db,
            action="node.copy",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=body.destination_parent_id,
            request_id=get_request_id(request),
            context={"count": len(copied)},
            logger=rt.logger,
        )
    return BulkNodesResponse(items=copied)


@router.post("/nodes/bulk-trash", status_code=204)
async def bulk_trash_nodes(
    body: BulkNodeIdsRequest,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_mutation_auth),
) -> Response:
    if not rt.settings.is_local_drive_mode:
        raise ProblemError(400, "unsupported_mode", "Bulk trash is supported in Live Local Drive mode.")
    for nid in body.node_ids:
        local_drive.trash_node(rt.settings, ctx.user, node_id=nid)
    with write_transaction(rt.session_factory) as db:
        record_audit_event(
            db,
            action="node.bulk_trash",
            result="success",
            actor_id=ctx.user.id,
            target_type="node",
            target_id=body.node_ids[0],
            request_id=get_request_id(request),
            context={"count": len(body.node_ids)},
            logger=rt.logger,
        )
    response.status_code = 204
    return response
