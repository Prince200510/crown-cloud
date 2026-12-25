"""Durable background jobs: journaled subtree purge, WAL checkpoint, and upload expiry."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.engine import write_transaction
from app.db.models import (
    Grant,
    Job,
    Node,
    Operation,
    StorageObject,
    StoreMetadata,
    Upload,
    UploadPart,
    utc_now_iso,
)
from app.services.audit import record_audit_event
from app.storage.transfers import staging_part_path
from app.storage.volume import derive_object_path


def queue_purge_subtree(
    db: Session,
    *,
    root_node: Node,
    actor_id: str,
    request_id: str | None,
    logger: logging.Logger | None,
) -> tuple[str, str, list[str], list[str]]:
    """Mark trashed subtree as purging and journal operations + jobs rows inside caller's transaction."""
    meta = db.execute(select(StoreMetadata).where(StoreMetadata.id == 1)).scalar_one_or_none()
    if meta is not None and meta.purge_blocked_by_backup_run_id is not None:
        raise RuntimeError("purge_blocked_by_backup")

    rows = db.execute(
        text(
            """
            WITH RECURSIVE sub(id, object_id, depth, hop) AS (
                SELECT id, object_id, depth, 0 FROM nodes WHERE id = :nid
                UNION ALL
                SELECT c.id, c.object_id, c.depth, s.hop + 1
                FROM nodes c JOIN sub s ON c.parent_id = s.id
                WHERE s.hop < 64
            )
            SELECT id, object_id, depth FROM sub ORDER BY depth DESC
            """
        ),
        {"nid": root_node.id},
    ).mappings().all()

    node_ids_bottom_up = [str(r["id"]) for r in rows]
    object_ids = [str(r["object_id"]) for r in rows if r["object_id"] is not None]

    now = utc_now_iso()
    # Remove any grants targeting nodes in this purged subtree
    db.execute(delete(Grant).where(Grant.folder_id.in_(node_ids_bottom_up)))

    # Mark nodes as purging (keeping trashed_at populated for CHECK invariant)
    for nid in node_ids_bottom_up:
        n = db.execute(select(Node).where(Node.id == nid)).scalar_one()
        n.state = "purging"
        if n.trashed_at is None:
            n.trashed_at = now
        if n.trashed_by is None:
            n.trashed_by = actor_id
        db.add(n)

    if object_ids:
        db.execute(
            update(StorageObject)
            .where(StorageObject.id.in_(object_ids))
            .values(state="purging")
        )

    op_id = str(uuid.uuid4())
    job_run_id = str(uuid.uuid4())
    db.add(
        Operation(
            id=op_id,
            kind="purge_node",
            target_id=root_node.id,
            phase="prepared",
            payload_json=json.dumps(
                {"node_ids": node_ids_bottom_up, "object_ids": object_ids},
                separators=(",", ":"),
            ),
            created_at=now,
            updated_at=now,
        )
    )
    db.add(
        Job(
            run_id=job_run_id,
            kind="purge_subtree",
            target_id=root_node.id,
            status="queued",
            created_at=now,
            updated_at=now,
        )
    )
    record_audit_event(
        db,
        action="node.purge_queued",
        result="success",
        actor_id=actor_id,
        target_type="node",
        target_id=root_node.id,
        request_id=request_id,
        context={"node_count": len(node_ids_bottom_up), "object_count": len(object_ids)},
        logger=logger,
    )
    return job_run_id, op_id, node_ids_bottom_up, object_ids


async def execute_purge_job(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    job_run_id: str,
    op_id: str,
    node_ids_bottom_up: list[str],
    object_ids: list[str],
    actor_id: str,
    request_id: str | None = None,
    logger: logging.Logger | None = None,
) -> None:
    """Unlink physical object files with bounded sharing-violation retries, then delete purging nodes."""
    now = utc_now_iso()
    with write_transaction(session_factory) as db:
        db.execute(update(Operation).where(Operation.id == op_id).values(phase="executing", updated_at=now))
        db.execute(
            update(Job)
            .where(Job.run_id == job_run_id)
            .values(status="running", started_at=now, heartbeat_at=now, updated_at=now)
        )

    unlinked: list[str] = []
    failed_objs: list[str] = []
    for oid in object_ids:
        obj_path = derive_object_path(settings.objects_dir, oid)
        ok = False
        for attempt in range(4):
            try:
                obj_path.unlink(missing_ok=True)
                ok = True
                break
            except PermissionError:
                await asyncio.sleep(0.25 * (attempt + 1))
            except OSError:
                break
        if ok:
            unlinked.append(oid)
        else:
            failed_objs.append(oid)

    done = utc_now_iso()
    with write_transaction(session_factory) as db:
        if unlinked:
            db.execute(
                update(StorageObject)
                .where(StorageObject.id.in_(unlinked))
                .values(state="purged", purged_at=done)
            )
        if failed_objs:
            db.execute(
                update(Operation)
                .where(Operation.id == op_id)
                .values(phase="executing", retries=Operation.retries + 1, last_error_code="sharing_violation", updated_at=done)
            )
            db.execute(
                update(Job)
                .where(Job.run_id == job_run_id)
                .values(status="failed", finished_at=done, updated_at=done, error_code="sharing_violation")
            )
            return

        # Remove historical upload rows referencing the permanently purged nodes (audit events remain immutable)
        if node_ids_bottom_up:
            up_ids = (
                db.execute(
                    select(Upload.id).where(
                        Upload.node_id.in_(node_ids_bottom_up) | Upload.parent_id.in_(node_ids_bottom_up)
                    )
                )
                .scalars()
                .all()
            )
            if up_ids:
                db.execute(delete(UploadPart).where(UploadPart.upload_id.in_(up_ids)))
                db.execute(delete(Upload).where(Upload.id.in_(up_ids)))

        for nid in node_ids_bottom_up:
            db.execute(delete(Node).where(Node.id == nid, Node.state == "purging"))
        db.execute(
            update(Operation)
            .where(Operation.id == op_id)
            .values(phase="completed", completed_at=done, updated_at=done)
        )
        db.execute(
            update(Job)
            .where(Job.run_id == job_run_id)
            .values(status="succeeded", finished_at=done, last_success_at=done, updated_at=done)
        )
        record_audit_event(
            db,
            action="node.purge_completed",
            result="success",
            actor_id=actor_id,
            target_type="job",
            target_id=job_run_id,
            request_id=request_id,
            context={"purged_objects": len(unlinked), "purged_nodes": len(node_ids_bottom_up)},
            logger=logger,
        )


def run_wal_checkpoint(session_factory: sessionmaker[Session]) -> tuple[int, int, int]:
    """Run passive WAL checkpoint; returns (busy, log_frames, checkpointed_frames)."""
    session = session_factory()
    try:
        row = session.execute(text("PRAGMA wal_checkpoint(PASSIVE);")).one()
        return int(row[0]), int(row[1]), int(row[2])
    finally:
        session.close()


def sweep_expired_uploads(session_factory: sessionmaker[Session], settings: Settings) -> int:
    now = utc_now_iso()
    cleaned = 0
    with write_transaction(session_factory) as db:
        expired = (
            db.execute(
                select(Upload).where(
                    Upload.status.in_(("initiated", "uploading")),
                    Upload.expires_at <= now,
                )
            )
            .scalars()
            .all()
        )
        for up in expired:
            staging_part_path(settings, up.object_id).unlink(missing_ok=True)
            old_nid = up.node_id
            up.status = "expired"
            up.failure_code = "upload_expired"
            up.node_id = None
            up.updated_at = now
            db.add(up)
            db.flush()
            if old_nid:
                db.execute(delete(Node).where(Node.id == old_nid, Node.state == "pending"))
            db.execute(update(StorageObject).where(StorageObject.id == up.object_id).values(state="aborted"))
            cleaned += 1
    return cleaned
