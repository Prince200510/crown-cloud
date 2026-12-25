"""Scoped activity feed route (/api/v1/activity)."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.dependencies import AppRuntime, get_runtime, require_auth
from app.api.errors import ProblemError
from app.api.schemas.models import ActivityItem, ActivityListResponse
from app.db.engine import read_session
from app.db.models import AuditEvent
from app.db.repositories import decode_cursor, encode_cursor
from app.security.policy import MASK_R
from app.security.sessions import AuthenticatedContext

router = APIRouter(prefix="/activity", tags=["Operations"])

W_ONLY_ALLOWED_ACTIONS = frozenset(
    {
        "auth.login",
        "auth.logout",
        "auth.password_changed",
        "auth.mfa_verify",
        "auth.recovery_code_used",
        "upload.initiated",
        "upload.complete",
        "upload.failed",
        "upload.quarantined",
        "upload.cancelled",
        "node.create_folder",
    }
)


@router.get("", response_model=ActivityListResponse)
async def list_activity(
    action: str | None = Query(default=None, max_length=64),
    actor_id: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    ctx: AuthenticatedContext = Depends(require_auth),
) -> ActivityListResponse:
    if actor_id is not None and ctx.user.role != "admin":
        raise ProblemError(403, "admin_required", "Filtering activity by another actor requires administrator privileges.")

    before_seq: int | None = None
    if cursor:
        try:
            before_seq = int(decode_cursor(cursor)["seq"])
        except Exception as exc:
            raise ProblemError(422, "invalid_cursor", "Invalid pagination cursor.") from exc

    with read_session(rt.session_factory) as db:
        stmt = select(AuditEvent)
        if ctx.user.role == "admin":
            if actor_id:
                stmt = stmt.where(AuditEvent.actor_id == actor_id)
        else:
            stmt = stmt.where(AuditEvent.actor_id == ctx.user.id)
            if (ctx.user.capability_mask & MASK_R) == 0:
                stmt = stmt.where(AuditEvent.action.in_(W_ONLY_ALLOWED_ACTIONS))

        if action:
            stmt = stmt.where(AuditEvent.action == action)
        if before_seq is not None:
            stmt = stmt.where(AuditEvent.seq < before_seq)

        rows = db.execute(stmt.order_by(AuditEvent.seq.desc()).limit(limit + 1)).scalars().all()
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cur = encode_cursor({"seq": page[-1].seq}) if has_more else None

    return ActivityListResponse(
        items=[
            ActivityItem(
                id=e.id,
                actor_id=e.actor_id,
                target_type=e.target_type,
                target_id=e.target_id,
                action=e.action,
                result=e.result,  # type: ignore[arg-type]
                bytes=e.bytes,
                occurred_at=e.occurred_at,
                # Detailed context logs are strictly admin-only
                context=json.loads(e.context_json) if (ctx.user.role == "admin" and e.context_json) else None,
            )
            for e in page
        ],
        next_cursor=next_cur,
    )
