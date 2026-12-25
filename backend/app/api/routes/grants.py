"""Admin-only folder grant editor routes (/api/v1/users/{id}/grants)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete, select, text

from app.api.dependencies import AppRuntime, get_runtime, require_admin, require_admin_fresh
from app.api.errors import ProblemError, get_request_id
from app.api.schemas.models import GrantView, PutUserGrantsRequest, UserGrantsResponse
from app.db.engine import read_session, write_transaction
from app.db.models import Grant, Node, User, utc_now_iso
from app.security.policy import MASK_TO_STR, STR_TO_MASK, resolve_folder_access
from app.security.sessions import AuthenticatedContext, revoke_all_user_sessions_and_challenges
from app.services.audit import record_audit_event

router = APIRouter(prefix="/users", tags=["Admin Users"])


def _admin_folder_path(db, folder_id: str) -> str:
    rows = db.execute(
        text(
            """
            WITH RECURSIVE anc(id, parent_id, name, hop) AS (
                SELECT id, parent_id, name, 0 FROM nodes WHERE id = :fid
                UNION ALL
                SELECT p.id, p.parent_id, p.name, a.hop + 1
                FROM nodes p JOIN anc a ON p.id = a.parent_id
                WHERE a.hop < 64
            )
            SELECT name, parent_id FROM anc ORDER BY hop DESC
            """
        ),
        {"fid": folder_id},
    ).mappings().all()
    parts = [r["name"] for r in rows if r["parent_id"] is not None]
    return "/" + "/".join(parts)


def _build_grants_response(db, user: User) -> UserGrantsResponse:
    rows = db.execute(
        select(Grant, Node)
        .join(Node, Node.id == Grant.folder_id)
        .where(Grant.user_id == user.id)
        .order_by(Node.depth.asc(), Node.name_key.asc())
    ).all()
    views: list[GrantView] = []
    for grant, node in rows:
        acc = resolve_folder_access(db, user, node.id)
        views.append(
            GrantView(
                folder_id=node.id,
                folder_name=node.name,
                folder_path_for_admin=_admin_folder_path(db, node.id),
                explicit_mask=MASK_TO_STR[grant.mask],  # type: ignore[arg-type]
                effective_mask=MASK_TO_STR[acc.effective_mask],  # type: ignore[arg-type]
                entry_type=grant.entry_type,  # type: ignore[arg-type]
                changed_at=grant.changed_at,
            )
        )
    return UserGrantsResponse(
        user_id=user.id,
        capability_mask=MASK_TO_STR[user.capability_mask],  # type: ignore[arg-type]
        grants=views,
    )


@router.get("/{id}/grants", response_model=UserGrantsResponse)
async def get_user_grants(
    id: str,
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> UserGrantsResponse:
    with read_session(rt.session_factory) as db:
        user = db.execute(select(User).where(User.id == id, User.deleted_at.is_(None))).scalar_one_or_none()
        if user is None:
            raise ProblemError(404, "not_found", "Resource not found.")
        return _build_grants_response(db, user)


@router.put("/{id}/grants", response_model=UserGrantsResponse)
async def put_user_grants(
    id: str,
    body: PutUserGrantsRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_admin_fresh),
) -> UserGrantsResponse:
    rid = get_request_id(request)
    now = utc_now_iso()

    # Validate duplicate folder IDs & mask/entry_type invariants before DB write
    seen_folders: set[str] = set()
    for item in body.grants:
        if item.folder_id in seen_folders:
            raise ProblemError(422, "duplicate_grant_folder", "Duplicate folder_id in grants payload.")
        seen_folders.add(item.folder_id)
        if item.mask == "NONE" and item.entry_type != "override":
            raise ProblemError(
                422,
                "invalid_grant_entry_type",
                "Explicit NONE (mask=0) denial grants must use entry_type='override'.",
            )

    with write_transaction(rt.session_factory) as db:
        user = db.execute(select(User).where(User.id == id, User.deleted_at.is_(None))).scalar_one_or_none()
        if user is None:
            raise ProblemError(404, "not_found", "Resource not found.")

        for item in body.grants:
            folder = db.execute(select(Node).where(Node.id == item.folder_id)).scalar_one_or_none()
            if folder is None or folder.kind != "folder" or folder.parent_id is None:
                raise ProblemError(422, "invalid_folder", f"Folder {item.folder_id} is not a grantable folder.")

        db.execute(delete(Grant).where(Grant.user_id == user.id))
        for item in body.grants:
            db.add(
                Grant(
                    user_id=user.id,
                    folder_id=item.folder_id,
                    mask=STR_TO_MASK[item.mask],
                    entry_type=item.entry_type,
                    changed_by=ctx.user.id,
                    changed_at=now,
                )
            )

        # Revoke active sessions immediately on permission change
        user.auth_version += 1
        user.updated_at = now
        db.add(user)
        revoke_all_user_sessions_and_challenges(db, user.id, reason="grants_changed")

        record_audit_event(
            db,
            action="grant.update",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=user.id,
            request_id=rid,
            context={"grant_count": len(body.grants)},
            logger=rt.logger,
        )
        db.flush()
        return _build_grants_response(db, user)
