"""Idempotent startup crash reconciliation (Section 5 step 5 of CrownCloud-Architecture.md)."""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.engine import write_transaction
from app.db.models import (
    Job,
    Node,
    Operation,
    StorageObject,
    StoreMetadata,
    Upload,
    UploadPart,
    User,
    utc_now_iso,
)
from app.security.policy import resolve_folder_access
from app.services.audit import record_audit_event
from app.storage.integrity import atomic_publish_no_clobber, stream_file_sha256_and_size
from app.storage.transfers import quarantine_file_path, staging_part_path
from app.storage.volume import check_volume_health, derive_object_path


@dataclass(slots=True)
class ReconciliationSummary:
    truncated_tails: int = 0
    quarantined_short_files: int = 0
    expired_uploads: int = 0
    completed_publishes: int = 0
    completed_purges: int = 0
    held_for_review: int = 0
    flagged_missing_objects: int = 0


def reconcile_on_startup(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    logger: logging.Logger | None = None,
) -> ReconciliationSummary:
    """Reconcile open operations, uncommitted tails, abandoned reservations, and missing objects before writes.

    Idempotent: safe to run repeatedly after multiple interruptions. Never deletes unexplained files.
    """
    summary = ReconciliationSummary()
    run_id = str(uuid.uuid4())
    started = utc_now_iso()

    with write_transaction(session_factory) as db:
        meta = db.execute(select(StoreMetadata).where(StoreMetadata.id == 1)).scalar_one_or_none()
        store_uuid = meta.store_uuid if meta else None
        db.add(
            Job(
                run_id=run_id,
                kind="reconcile_startup",
                status="running",
                started_at=started,
                heartbeat_at=started,
                created_at=started,
                updated_at=started,
            )
        )

    health = check_volume_health(settings, store_uuid)
    if not health.objects_ok:
        # Never infer deletion when objects volume is unavailable!
        now = utc_now_iso()
        with write_transaction(session_factory) as db:
            db.execute(
                update(Job)
                .where(Job.run_id == run_id)
                .values(status="failed", finished_at=now, updated_at=now, error_code=health.reason or "objects_unavailable")
            )
        return summary

    # 1. Reconcile open operations (publish_upload and purge_node/purge_object)
    with write_transaction(session_factory) as db:
        open_ops = (
            db.execute(
                select(Operation).where(Operation.phase.in_(("prepared", "executing")))
            )
            .scalars()
            .all()
        )
        for op in open_ops:
            payload = json.loads(op.payload_json) if op.payload_json else {}
            now = utc_now_iso()

            if op.kind == "publish_upload":
                up = db.execute(select(Upload).where(Upload.id == op.target_id)).scalar_one_or_none()
                object_id = payload.get("object_id") or (up.object_id if up else None)
                node_id = payload.get("node_id") or (up.node_id if up else None)
                detected_mime = payload.get("detected_mime", "application/octet-stream")
                if not up or not object_id or not node_id:
                    op.phase = "needs_review"
                    op.last_error_code = "ambiguous_publish_metadata"
                    op.updated_at = now
                    summary.held_for_review += 1
                    continue

                owner = db.execute(select(User).where(User.id == up.owner_id)).scalar_one_or_none()
                still_allowed = False
                if owner is not None and owner.active == 1 and owner.deleted_at is None:
                    acc = resolve_folder_access(db, owner, up.parent_id)
                    still_allowed = acc.exists_active and acc.can_write

                dst_path = derive_object_path(settings.objects_dir, object_id)
                part_path = staging_part_path(settings, object_id)
                pending_node = db.execute(select(Node).where(Node.id == node_id)).scalar_one_or_none()

                if not still_allowed or pending_node is None:
                    op.phase = "needs_review"
                    op.last_error_code = "revoked_before_recovery"
                    op.updated_at = now
                    up.status = "needs_review"
                    up.failure_code = "revoked_before_recovery"
                    up.updated_at = now
                    summary.held_for_review += 1
                    continue

                verified_ready = False
                if dst_path.is_file():
                    sha, sz = stream_file_sha256_and_size(dst_path)
                    if sha == op.expected_sha256 and sz == op.expected_bytes:
                        part_path.unlink(missing_ok=True)
                        verified_ready = True
                elif part_path.is_file():
                    sha, sz = stream_file_sha256_and_size(part_path)
                    if sha == op.expected_sha256 and sz == op.expected_bytes:
                        atomic_publish_no_clobber(part_path, dst_path, storage_root=settings.cc_storage_root)
                        verified_ready = True

                if verified_ready:
                    db.execute(
                        update(StorageObject)
                        .where(StorageObject.id == object_id)
                        .values(
                            byte_count=op.expected_bytes,
                            sha256=op.expected_sha256,
                            detected_mime=detected_mime,
                            state="ready",
                            verified_at=now,
                        )
                    )
                    if pending_node.state == "pending":
                        pending_node.state = "active"
                        pending_node.revision += 1
                        pending_node.modified_at = now
                        db.add(pending_node)
                    up.status = "completed"
                    up.computed_sha256 = op.expected_sha256
                    up.completed_at = now
                    up.updated_at = now
                    op.phase = "completed"
                    op.completed_at = now
                    op.updated_at = now
                    summary.completed_publishes += 1
                else:
                    op.phase = "needs_review"
                    op.last_error_code = "object_hash_unverified"
                    op.updated_at = now
                    up.status = "needs_review"
                    up.failure_code = "object_hash_unverified"
                    up.updated_at = now
                    summary.held_for_review += 1

            elif op.kind in ("purge_node", "purge_object"):
                object_ids: list[str] = payload.get("object_ids", [])
                node_ids: list[str] = payload.get("node_ids", [])
                all_unlinked = True
                for oid in object_ids:
                    obj_path = derive_object_path(settings.objects_dir, oid)
                    try:
                        obj_path.unlink(missing_ok=True)
                    except OSError:
                        all_unlinked = False
                        continue
                    db.execute(
                        update(StorageObject)
                        .where(StorageObject.id == oid)
                        .values(state="purged", purged_at=now)
                    )
                if all_unlinked:
                    if node_ids:
                        up_ids = (
                            db.execute(
                                select(Upload.id).where(
                                    Upload.node_id.in_(node_ids) | Upload.parent_id.in_(node_ids)
                                )
                            )
                            .scalars()
                            .all()
                        )
                        if up_ids:
                            db.execute(delete(UploadPart).where(UploadPart.upload_id.in_(up_ids)))
                            db.execute(delete(Upload).where(Upload.id.in_(up_ids)))
                    for nid in node_ids:
                        db.execute(delete(Node).where(Node.id == nid, Node.state == "purging"))
                    op.phase = "completed"
                    op.completed_at = now
                    op.updated_at = now
                    summary.completed_purges += 1
                else:
                    op.retries += 1
                    op.last_error_code = "sharing_violation_retry"
                    op.updated_at = now

    # 2. Reconcile in-flight uploads: truncate tails, quarantine short files, expire abandoned uploads
    now = utc_now_iso()
    with write_transaction(session_factory) as db:
        in_flight = (
            db.execute(select(Upload).where(Upload.status.in_(("initiated", "uploading", "completing", "scanning"))))
            .scalars()
            .all()
        )
        for up in in_flight:
            part_path = staging_part_path(settings, up.object_id)

            # Abandoned / expired reservations
            if now >= up.expires_at and up.status in ("initiated", "uploading"):
                part_path.unlink(missing_ok=True)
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
                summary.expired_uploads += 1
                continue

            if not part_path.is_file():
                if up.durable_offset > 0:
                    old_nid = up.node_id
                    up.status = "quarantined"
                    up.failure_code = "staging_missing"
                    up.node_id = None
                    up.updated_at = now
                    db.add(up)
                    db.flush()
                    if old_nid:
                        db.execute(delete(Node).where(Node.id == old_nid, Node.state == "pending"))
                    db.execute(
                        update(StorageObject).where(StorageObject.id == up.object_id).values(state="quarantined")
                    )
                    summary.quarantined_short_files += 1
                continue

            actual_size = part_path.stat().st_size
            if actual_size > up.durable_offset:
                with open(part_path, "r+b") as fh:
                    fh.truncate(up.durable_offset)
                    fh.flush()
                    os.fsync(fh.fileno())
                summary.truncated_tails += 1
            elif actual_size < up.durable_offset:
                settings.quarantine_dir.mkdir(parents=True, exist_ok=True)
                os.replace(part_path, quarantine_file_path(settings, up.object_id))
                old_nid = up.node_id
                up.status = "quarantined"
                up.failure_code = "short_staging_file"
                up.node_id = None
                up.updated_at = now
                db.add(up)
                db.flush()
                if old_nid:
                    db.execute(delete(Node).where(Node.id == old_nid, Node.state == "pending"))
                db.execute(
                    update(StorageObject).where(StorageObject.id == up.object_id).values(state="quarantined")
                )
                summary.quarantined_short_files += 1
            elif up.status in ("completing", "scanning"):
                # Interrupted before publish intent; reset safely back to uploading so client/admin can complete
                up.status = "uploading"
                up.updated_at = now
                db.add(up)

    # 3. Verify ready objects exist on mounted objects volume (flag missing, NEVER delete metadata)
    with write_transaction(session_factory) as db:
        ready_objs = (
            db.execute(select(StorageObject).where(StorageObject.state == "ready")).scalars().all()
        )
        for obj in ready_objs:
            if not derive_object_path(settings.objects_dir, obj.id).is_file():
                obj.state = "missing"
                db.add(obj)
                summary.flagged_missing_objects += 1

        done_now = utc_now_iso()
        db.execute(update(StoreMetadata).where(StoreMetadata.id == 1).values(last_reconciled_at=done_now))
        db.execute(
            update(Job)
            .where(Job.run_id == run_id)
            .values(status="succeeded", finished_at=done_now, last_success_at=done_now, updated_at=done_now)
        )
        record_audit_event(
            db,
            action="system.reconcile",
            result="success",
            target_type="system",
            context={
                "truncated_tails": summary.truncated_tails,
                "quarantined_short_files": summary.quarantined_short_files,
                "expired_uploads": summary.expired_uploads,
                "completed_publishes": summary.completed_publishes,
                "completed_purges": summary.completed_purges,
                "held_for_review": summary.held_for_review,
                "flagged_missing_objects": summary.flagged_missing_objects,
            },
            logger=logger,
        )

    return summary
