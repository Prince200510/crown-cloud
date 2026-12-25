"""Admin-only account and session management routes (/api/v1/users)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import delete, select, update

from app.api.dependencies import (
    AppRuntime,
    get_runtime,
    require_admin,
    require_admin_fresh,
    require_admin_mutation,
)
from app.api.errors import ProblemError, get_request_id
from app.api.schemas.models import (
    AdminSessionItem,
    AdminUserRecord,
    CreateUserRequest,
    ResetPasswordRequest,
    SessionListResponse,
    UpdateUserRequest,
    UserListResponse,
)
from app.db.engine import read_session, write_transaction
from app.db.models import (
    Grant,
    Node,
    RecoveryCode,
    SessionRecord,
    StorageObject,
    TotpFactor,
    Upload,
    User,
    utc_now_iso,
)
from app.db.repositories import decode_cursor, encode_cursor, user_has_active_totp
from app.security.passwords import hash_password, normalize_email, validate_new_password
from app.security.policy import MASK_TO_STR, STR_TO_MASK
from app.security.sessions import (
    AuthenticatedContext,
    is_reauth_fresh,
    revoke_all_user_sessions_and_challenges,
)
from app.services.audit import record_audit_event
from app.storage.transfers import ACTIVE_UPLOAD_STATUSES, staging_part_path

router = APIRouter(prefix="/users", tags=["Admin Users"])


def _to_admin_user(user: User, *, totp_enabled: bool) -> AdminUserRecord:
    return AdminUserRecord(
        id=user.id,
        email=user.email,
        role=user.role,  # type: ignore[arg-type]
        capability_mask=MASK_TO_STR[user.capability_mask],  # type: ignore[arg-type]
        quota_bytes=user.quota_bytes,
        active=bool(user.active),
        must_change=bool(user.must_change),
        totp_enabled=totp_enabled,
        created_at=user.created_at,
        deleted_at=user.deleted_at,
    )


@router.get("", response_model=UserListResponse)
async def list_users(
    include_deleted: bool = Query(default=False),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> UserListResponse:
    offset_created: str | None = None
    offset_id: str | None = None
    if cursor:
        try:
            cur = decode_cursor(cursor)
            offset_created = str(cur["created_at"])
            offset_id = str(cur["id"])
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc

    with read_session(rt.session_factory) as db:
        stmt = select(User)
        if not include_deleted:
            stmt = stmt.where(User.deleted_at.is_(None))
        if offset_created and offset_id:
            stmt = stmt.where(
                (User.created_at > offset_created)
                | ((User.created_at == offset_created) & (User.id > offset_id))
            )
        stmt = stmt.order_by(User.created_at.asc(), User.id.asc()).limit(limit + 1)
        rows = db.execute(stmt).scalars().all()
        has_more = len(rows) > limit
        page = rows[:limit]
        items = [_to_admin_user(u, totp_enabled=user_has_active_totp(db, u.id)) for u in page]
        next_cur = encode_cursor({"created_at": page[-1].created_at, "id": page[-1].id}) if has_more else None
    return UserListResponse(items=items, next_cursor=next_cur)


@router.post("", response_model=AdminUserRecord, status_code=201)
async def create_user(
    body: CreateUserRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_admin_mutation),
) -> AdminUserRecord:
    if body.role == "admin" and not is_reauth_fresh(ctx.session, rt.settings):
        raise ProblemError(403, "reauth_required", "Fresh authentication is required to create an administrator.")
    if body.role == "admin" and body.capability_mask != "RW":
        raise ProblemError(
            422,
            "validation_error",
            "Administrator accounts must have RW capability_mask.",
            errors=[{"field": "capability_mask", "code": "invalid_admin_mask", "message": "Admin requires RW."}],
        )

    try:
        display_email, email_key = normalize_email(str(body.email))
    except ValueError as exc:
        raise ProblemError(422, "validation_error", str(exc)) from exc

    pw_errors = validate_new_password(body.temporary_password, email=display_email)
    if pw_errors:
        raise ProblemError(
            422,
            "weak_password",
            "Temporary password does not meet security requirements.",
            errors=[{"field": "temporary_password", "code": "weak_password", "message": m} for m in pw_errors],
        )

    pw_hash = await hash_password(body.temporary_password)
    now = utc_now_iso()
    user_id = str(uuid.uuid4())
    rid = get_request_id(request)

    with write_transaction(rt.session_factory) as db:
        existing = db.execute(select(User.id).where(User.email_key == email_key)).first()
        if existing is not None:
            raise ProblemError(409, "email_exists", "An account with this email already exists.")
        user = User(
            id=user_id,
            email=display_email,
            email_key=email_key,
            password_hash=pw_hash,
            role=body.role,
            capability_mask=STR_TO_MASK[body.capability_mask],
            quota_bytes=body.quota_bytes,
            active=1,
            must_change=1,
            auth_version=1,
            created_at=now,
            updated_at=now,
        )
        db.add(user)
        record_audit_event(
            db,
            action="user.create",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=user_id,
            request_id=rid,
            context={"role": body.role, "capability_mask": body.capability_mask},
            logger=rt.logger,
        )
    return _to_admin_user(user, totp_enabled=False)


@router.patch("/{id}", response_model=AdminUserRecord)
async def update_user(
    id: str,
    body: UpdateUserRequest,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_admin_mutation),
) -> AdminUserRecord:
    sensitive = body.role is not None or body.active is not None
    if sensitive and not is_reauth_fresh(ctx.session, rt.settings):
        raise ProblemError(403, "reauth_required", "Fresh authentication is required for role or active status changes.")

    rid = get_request_id(request)
    now = utc_now_iso()
    fields_set = body.model_fields_set

    with write_transaction(rt.session_factory) as db:
        user = db.execute(select(User).where(User.id == id)).scalar_one_or_none()
        if user is None or user.deleted_at is not None:
            raise ProblemError(404, "not_found", "Resource not found.")

        revoke_needed = False
        if "role" in fields_set and body.role is not None and body.role != user.role:
            user.role = body.role
            if body.role == "admin":
                user.capability_mask = 3
            revoke_needed = True

        if "capability_mask" in fields_set and body.capability_mask is not None:
            new_mask = STR_TO_MASK[body.capability_mask]
            if user.role == "admin" and new_mask != 3:
                raise ProblemError(422, "validation_error", "Administrator accounts must retain RW capability.")
            if new_mask != user.capability_mask:
                user.capability_mask = new_mask
                revoke_needed = True

        if "active" in fields_set and body.active is not None:
            new_active = 1 if body.active else 0
            if new_active != user.active:
                user.active = new_active
                revoke_needed = True

        if "quota_bytes" in fields_set:
            user.quota_bytes = body.quota_bytes

        if revoke_needed:
            user.auth_version += 1
        user.updated_at = now
        db.add(user)
        db.flush()  # Fires trg_users_protect_last_active_admin immediately

        if revoke_needed:
            revoke_all_user_sessions_and_challenges(
                db,
                user.id,
                reason="account_updated",
                exclude_session_id=ctx.session.id if (user.id == ctx.user.id and user.active == 1) else None,
            )

        record_audit_event(
            db,
            action="user.update",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=user.id,
            request_id=rid,
            context={"role": user.role, "capability_mask": MASK_TO_STR[user.capability_mask], "active": bool(user.active)},
            logger=rt.logger,
        )
        totp_on = user_has_active_totp(db, user.id)
    return _to_admin_user(user, totp_enabled=totp_on)


@router.delete("/{id}", status_code=204)
async def delete_user(
    id: str,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_admin_fresh),
) -> Response:
    """Soft-retire user: revoke access, remove grants, cancel in-flight uploads; retain files & audit history."""
    rid = get_request_id(request)
    now = utc_now_iso()

    with write_transaction(rt.session_factory) as db:
        user = db.execute(select(User).where(User.id == id)).scalar_one_or_none()
        if user is None or user.deleted_at is not None:
            raise ProblemError(404, "not_found", "Resource not found.")

        # Retire user (fires trg_users_protect_last_active_admin if sole active admin!)
        user.active = 0
        user.role = "user"
        user.capability_mask = 0
        user.password_hash = "!deleted"
        user.deleted_at = now
        user.auth_version += 1
        user.email_key = f"deleted:{user.id}:{user.email_key}"
        user.updated_at = now
        db.add(user)
        db.flush()

        # Revoke sessions, challenges, MFA, recovery codes, and all grants
        revoke_all_user_sessions_and_challenges(db, user.id, reason="user_deleted")
        db.execute(
            update(TotpFactor)
            .where(TotpFactor.user_id == user.id, TotpFactor.status != "disabled")
            .values(status="disabled", disabled_at=now)
        )
        db.execute(
            update(RecoveryCode)
            .where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None), RecoveryCode.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.execute(delete(Grant).where(Grant.user_id == user.id))

        # Cancel in-flight uploads owned by retired user (committed files/objects are NEVER deleted)
        in_flight = (
            db.execute(select(Upload).where(Upload.owner_id == user.id, Upload.status.in_(ACTIVE_UPLOAD_STATUSES)))
            .scalars()
            .all()
        )
        for up in in_flight:
            staging_part_path(rt.settings, up.object_id).unlink(missing_ok=True)
            old_nid = up.node_id
            up.status = "cancelled"
            up.failure_code = "owner_deleted"
            up.node_id = None
            up.updated_at = now
            db.add(up)
            db.flush()
            if old_nid:
                db.execute(delete(Node).where(Node.id == old_nid, Node.state == "pending"))
            db.execute(update(StorageObject).where(StorageObject.id == up.object_id).values(state="aborted"))

        record_audit_event(
            db,
            action="user.delete",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=user.id,
            request_id=rid,
            logger=rt.logger,
        )

    response.status_code = 204
    return response


@router.post("/{id}/reset-password", status_code=204)
async def reset_user_password(
    id: str,
    body: ResetPasswordRequest,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_admin_fresh),
) -> Response:
    rid = get_request_id(request)
    with read_session(rt.session_factory) as db:
        target = db.execute(select(User).where(User.id == id)).scalar_one_or_none()
        if target is None or target.deleted_at is not None:
            raise ProblemError(404, "not_found", "Resource not found.")
        target_email = target.email

    pw_errors = validate_new_password(body.temporary_password, email=target_email)
    if pw_errors:
        raise ProblemError(
            422,
            "weak_password",
            "Temporary password does not meet security requirements.",
            errors=[{"field": "temporary_password", "code": "weak_password", "message": m} for m in pw_errors],
        )

    new_hash = await hash_password(body.temporary_password)
    now = utc_now_iso()
    with write_transaction(rt.session_factory) as db:
        user = db.execute(select(User).where(User.id == id)).scalar_one_or_none()
        if user is None or user.deleted_at is not None:
            raise ProblemError(404, "not_found", "Resource not found.")
        user.password_hash = new_hash
        user.must_change = 1
        user.auth_version += 1
        user.updated_at = now
        db.add(user)
        revoke_all_user_sessions_and_challenges(db, user.id, reason="admin_password_reset")
        record_audit_event(
            db,
            action="user.password_reset",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=user.id,
            request_id=rid,
            logger=rt.logger,
        )

    response.status_code = 204
    return response


@router.get("/{id}/sessions", response_model=SessionListResponse)
async def list_user_sessions(
    id: str,
    rt: AppRuntime = Depends(get_runtime),
    _ctx: AuthenticatedContext = Depends(require_admin),
) -> SessionListResponse:
    now = utc_now_iso()
    with read_session(rt.session_factory) as db:
        user = db.execute(select(User.id).where(User.id == id)).first()
        if user is None:
            raise ProblemError(404, "not_found", "Resource not found.")
        rows = (
            db.execute(
                select(SessionRecord)
                .where(
                    SessionRecord.user_id == id,
                    SessionRecord.revoked_at.is_(None),
                    SessionRecord.absolute_expires_at > now,
                )
                .order_by(SessionRecord.created_at.desc())
            )
            .scalars()
            .all()
        )
    return SessionListResponse(
        items=[
            AdminSessionItem(
                id=s.id,
                created_at=s.created_at,
                last_interaction_at=s.last_interaction_at,
                idle_expires_at=s.idle_expires_at,
                absolute_expires_at=s.absolute_expires_at,
                created_ip=s.created_ip,
            )
            for s in rows
        ]
    )


@router.delete("/{id}/sessions", status_code=204)
async def revoke_user_sessions(
    id: str,
    request: Request,
    response: Response,
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_admin_fresh),
) -> Response:
    rid = get_request_id(request)
    with write_transaction(rt.session_factory) as db:
        user = db.execute(select(User).where(User.id == id)).scalar_one_or_none()
        if user is None:
            raise ProblemError(404, "not_found", "Resource not found.")
        user.auth_version += 1
        user.updated_at = utc_now_iso()
        db.add(user)
        revoke_all_user_sessions_and_challenges(db, user.id, reason="admin_revoked")
        record_audit_event(
            db,
            action="user.sessions_revoked",
            result="success",
            actor_id=ctx.user.id,
            target_type="user",
            target_id=user.id,
            request_id=rid,
            logger=rt.logger,
        )
    response.status_code = 204
    return response
