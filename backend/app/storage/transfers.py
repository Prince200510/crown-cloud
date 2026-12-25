"""Chunked resumable uploads, streaming verification, quarantine, atomic publish, and single byte-range parsing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import psutil
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.engine import read_session, write_transaction
from app.db.models import (
    Job,
    Node,
    Operation,
    StorageObject,
    Upload,
    UploadPart,
    User,
    utc_now_iso,
)
from app.security.policy import resolve_folder_access
from app.services.audit import record_audit_event
from app.storage.integrity import (
    STREAM_BUFFER_BYTES,
    atomic_publish_no_clobber,
    sniff_mime_type,
    stream_file_sha256_and_size,
)
from app.storage.scanner import scan_file
from app.storage.volume import assert_no_reparse_ancestors, derive_object_path, is_reparse_point

ACTIVE_UPLOAD_STATUSES = ("initiated", "uploading", "completing", "scanning", "publishing")
_SINGLE_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class TransferError(Exception):
    def __init__(self, status_code: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail


class UploadLockManager:
    """Bounded per-upload asyncio lock table."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def get_lock(self, upload_id: str) -> asyncio.Lock:
        lock = self._locks.get(upload_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[upload_id] = lock
        return lock

    def release(self, upload_id: str) -> None:
        lock = self._locks.get(upload_id)
        if lock is not None and not lock.locked():
            self._locks.pop(upload_id, None)


def staging_part_path(settings: Settings, object_id: str) -> Path:
    return settings.staging_dir / f"{object_id}.part"


def quarantine_file_path(settings: Settings, object_id: str) -> Path:
    return settings.quarantine_dir / object_id


def check_upload_capacity(
    db: Session,
    settings: Settings,
    *,
    user: User,
    declared_size: int,
) -> None:
    """Enforce max file size, concurrent upload limit, per-user quota, and physical free-space floor."""
    if declared_size > settings.cc_max_file_bytes:
        raise TransferError(413, "payload_too_large", "Declared file size exceeds configured maximum.")

    active_count = int(
        db.execute(
            select(func.count())
            .select_from(Upload)
            .where(Upload.owner_id == user.id, Upload.status.in_(ACTIVE_UPLOAD_STATUSES))
        ).scalar_one()
    )
    if active_count >= settings.cc_max_concurrent_uploads_per_user:
        raise TransferError(429, "too_many_concurrent_uploads", "Maximum concurrent uploads reached.")

    total_pending = int(
        db.execute(
            select(func.coalesce(func.sum(Upload.declared_size - Upload.durable_offset), 0)).where(
                Upload.status.in_(ACTIVE_UPLOAD_STATUSES)
            )
        ).scalar_one()
    )

    if user.quota_bytes is not None:
        owned_committed = int(
            db.execute(
                select(func.coalesce(func.sum(StorageObject.byte_count), 0))
                .join(Node, Node.object_id == StorageObject.id)
                .where(
                    Node.creator_id == user.id,
                    Node.state.in_(("active", "trashed")),
                    StorageObject.state == "ready",
                )
            ).scalar_one()
        )
        owned_pending = int(
            db.execute(
                select(func.coalesce(func.sum(Upload.declared_size), 0)).where(
                    Upload.owner_id == user.id,
                    Upload.status.in_(ACTIVE_UPLOAD_STATUSES),
                )
            ).scalar_one()
        )
        if owned_committed + owned_pending + declared_size > user.quota_bytes:
            raise TransferError(507, "quota_exceeded", "Upload exceeds your storage quota.")

    usage = psutil.disk_usage(str(settings.cc_storage_root))
    if usage.free - total_pending - declared_size < settings.cc_min_free_bytes:
        raise TransferError(507, "insufficient_storage", "Insufficient available storage capacity for this upload.")


def precreate_staging_part(settings: Settings, object_id: str) -> Path:
    """Exclusively create staging/{object_id}.part without following reparse points."""
    settings.staging_dir.mkdir(parents=True, exist_ok=True)
    assert_no_reparse_ancestors(settings.staging_dir, settings.cc_storage_root)
    part_path = staging_part_path(settings, object_id)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(str(part_path), flags, 0o600)
    os.close(fd)
    return part_path


def _write_chunk_sync(part_path: Path, offset: int, data_chunks: list[bytes]) -> None:
    with open(part_path, "r+b") as fh:
        fh.seek(offset)
        for chunk in data_chunks:
            fh.write(chunk)
        fh.flush()
        os.fsync(fh.fileno())


def _truncate_part_sync(part_path: Path, durable_offset: int) -> None:
    with open(part_path, "r+b") as fh:
        fh.truncate(durable_offset)
        fh.flush()
        os.fsync(fh.fileno())


async def receive_upload_part(
    session_factory: sessionmaker[Session],
    settings: Settings,
    locks: UploadLockManager,
    *,
    upload_id: str,
    owner: User,
    offset: int,
    expected_sha256: str,
    body_stream: AsyncIterator[bytes],
) -> tuple[int, int, bool]:
    """Stream sequential chunk to staging .part file, verify SHA-256, fsync, and persist durable offset.

    Returns (durable_offset, declared_size, duplicate_ack).
    """
    lock = locks.get_lock(upload_id)
    async with lock:
        # Phase 1: Validate upload state, ownership, and live write permission
        with read_session(session_factory) as db:
            upload = db.execute(select(Upload).where(Upload.id == upload_id)).scalar_one_or_none()
            if upload is None or (upload.owner_id != owner.id and owner.role != "admin"):
                raise TransferError(404, "not_found", "Resource not found.")
            if upload.status not in ("initiated", "uploading"):
                raise TransferError(409, "invalid_upload_state", "Upload is not accepting parts.")
            now_iso = utc_now_iso()
            if now_iso >= upload.expires_at:
                raise TransferError(409, "upload_expired", "Upload reservation has expired.")
            acc = resolve_folder_access(db, owner, upload.parent_id)
            if not acc.exists_active or not acc.can_write:
                raise TransferError(403, "permission_denied", "Write access to destination folder was revoked.")

            existing_part = db.execute(
                select(UploadPart).where(UploadPart.upload_id == upload.id, UploadPart.offset == offset)
            ).scalar_one_or_none()

            durable_offset = upload.durable_offset
            declared_size = upload.declared_size
            chunk_size = upload.chunk_size
            object_id = upload.object_id

        # Handle idempotent duplicate retry vs gap
        if existing_part is not None:
            # Consume body stream to verify exact length & SHA-256 match
            hasher = hashlib.sha256()
            actual_len = 0
            async for buf in body_stream:
                if not buf:
                    continue
                actual_len += len(buf)
                if actual_len > existing_part.byte_length:
                    raise TransferError(409, "part_mismatch", "Duplicate part length does not match recorded part.")
                hasher.update(buf)
            actual_sha = hasher.hexdigest()
            if (
                actual_len == existing_part.byte_length
                and actual_sha == existing_part.sha256
                and actual_sha == expected_sha256
            ):
                return durable_offset, declared_size, True
            raise TransferError(409, "part_mismatch", "Duplicate part payload does not match recorded digest.")

        if offset != durable_offset:
            raise TransferError(409, "offset_mismatch", "Chunk offset does not match durable offset.")

        remaining = declared_size - durable_offset
        max_allowed = min(chunk_size, remaining)
        if max_allowed <= 0:
            raise TransferError(409, "upload_already_complete", "All declared bytes have already been uploaded.")

        part_path = staging_part_path(settings, object_id)
        if not part_path.is_file() or is_reparse_point(part_path):
            raise TransferError(503, "storage_unavailable", "Staging file is unavailable.")

        # Phase 2: Stream directly to disk in bounded buffers off event loop, enforcing actual byte count
        hasher = hashlib.sha256()
        actual_len = 0
        pending_buf: list[bytes] = []
        pending_bytes = 0
        write_cursor = offset
        try:
            async for chunk in body_stream:
                if not chunk:
                    continue
                actual_len += len(chunk)
                if actual_len > max_allowed:
                    raise TransferError(413, "payload_too_large", "Part exceeds configured chunk or remaining file size.")
                hasher.update(chunk)
                pending_buf.append(chunk)
                pending_bytes += len(chunk)
                if pending_bytes >= STREAM_BUFFER_BYTES:
                    batch = pending_buf
                    pending_buf = []
                    batch_offset = write_cursor
                    write_cursor += pending_bytes
                    pending_bytes = 0
                    await asyncio.to_thread(_write_chunk_sync, part_path, batch_offset, batch)

            if pending_buf:
                await asyncio.to_thread(_write_chunk_sync, part_path, write_cursor, pending_buf)
        except Exception:
            # Truncate any partial tail back to durable_offset
            await asyncio.to_thread(_truncate_part_sync, part_path, durable_offset)
            raise

        if actual_len == 0:
            raise TransferError(422, "empty_part", "Part body cannot be empty.")

        computed_sha = hasher.hexdigest()
        if computed_sha != expected_sha256:
            await asyncio.to_thread(_truncate_part_sync, part_path, durable_offset)
            raise TransferError(422, "part_hash_mismatch", "Part SHA-256 digest does not match X-Part-SHA256.")

        # Phase 3: Commit part + advance durable_offset in short BEGIN IMMEDIATE transaction
        now_iso = utc_now_iso()
        new_offset = offset + actual_len
        with write_transaction(session_factory) as db:
            up = db.execute(select(Upload).where(Upload.id == upload_id)).scalar_one_or_none()
            if up is None or up.status not in ("initiated", "uploading") or up.durable_offset != offset:
                await asyncio.to_thread(_truncate_part_sync, part_path, durable_offset)
                raise TransferError(409, "offset_mismatch", "Upload state changed concurrently.")
            db.add(
                UploadPart(
                    upload_id=upload_id,
                    offset=offset,
                    byte_length=actual_len,
                    sha256=computed_sha,
                    received_at=now_iso,
                )
            )
            up.durable_offset = new_offset
            up.status = "uploading"
            up.updated_at = now_iso
            db.add(up)

        return new_offset, declared_size, False


def _move_to_quarantine(settings: Settings, part_path: Path, object_id: str) -> None:
    settings.quarantine_dir.mkdir(parents=True, exist_ok=True)
    assert_no_reparse_ancestors(settings.quarantine_dir, settings.cc_storage_root)
    q_dst = quarantine_file_path(settings, object_id)
    if part_path.exists():
        os.replace(part_path, q_dst)


def _fail_or_quarantine_upload(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    upload_id: str,
    job_run_id: str | None,
    new_status: str,
    object_state: str,
    failure_code: str,
    quarantine: bool,
    request_id: str | None,
    logger: logging.Logger | None,
) -> None:
    now = utc_now_iso()
    with write_transaction(session_factory) as db:
        up = db.execute(select(Upload).where(Upload.id == upload_id)).scalar_one_or_none()
        if up is None:
            return
        part_path = staging_part_path(settings, up.object_id)
        if quarantine:
            _move_to_quarantine(settings, part_path, up.object_id)
        else:
            part_path.unlink(missing_ok=True)

        old_node_id = up.node_id
        up.status = new_status
        up.failure_code = failure_code
        up.node_id = None
        up.updated_at = now
        db.add(up)
        db.flush()

        if old_node_id is not None:
            db.execute(delete(Node).where(Node.id == old_node_id, Node.state == "pending"))

        db.execute(
            update(StorageObject)
            .where(StorageObject.id == up.object_id)
            .values(state=object_state)
        )
        if job_run_id:
            db.execute(
                update(Job)
                .where(Job.run_id == job_run_id)
                .values(status="failed", finished_at=now, updated_at=now, error_code=failure_code)
            )
        record_audit_event(
            db,
            action="upload.quarantined" if quarantine else "upload.failed",
            result="failure",
            actor_id=up.owner_id,
            target_type="upload",
            target_id=up.id,
            bytes_count=up.declared_size,
            request_id=request_id,
            context={"failure_code": failure_code},
            logger=logger,
        )


async def finalize_upload_job(
    session_factory: sessionmaker[Session],
    settings: Settings,
    locks: UploadLockManager,
    *,
    upload_id: str,
    job_run_id: str,
    request_id: str | None = None,
    logger: logging.Logger | None = None,
) -> None:
    """Durable background finalization: full SHA-256, magic MIME sniff, offline scan, atomic publish."""
    now = utc_now_iso()
    with write_transaction(session_factory) as db:
        up = db.execute(select(Upload).where(Upload.id == upload_id)).scalar_one_or_none()
        if up is None or up.status != "completing":
            return
        object_id = up.object_id
        declared_size = up.declared_size
        client_sha256 = up.client_sha256
        reserved_name = up.reserved_name
        node_id = up.node_id
        owner_id = up.owner_id
        parent_id = up.parent_id
        db.execute(
            update(Job)
            .where(Job.run_id == job_run_id)
            .values(status="running", started_at=now, heartbeat_at=now, updated_at=now)
        )

    part_path = staging_part_path(settings, object_id)
    if not part_path.is_file() or is_reparse_point(part_path):
        _fail_or_quarantine_upload(
            session_factory,
            settings,
            upload_id=upload_id,
            job_run_id=job_run_id,
            new_status="quarantined",
            object_state="quarantined",
            failure_code="staging_missing",
            quarantine=True,
            request_id=request_id,
            logger=logger,
        )
        return

    # Step 1: Full streaming SHA-256 + exact byte length verification off event loop
    computed_sha, actual_bytes = await asyncio.to_thread(stream_file_sha256_and_size, part_path)
    if actual_bytes != declared_size:
        _fail_or_quarantine_upload(
            session_factory,
            settings,
            upload_id=upload_id,
            job_run_id=job_run_id,
            new_status="failed",
            object_state="aborted",
            failure_code="size_mismatch",
            quarantine=False,
            request_id=request_id,
            logger=logger,
        )
        return
    if client_sha256 and computed_sha != client_sha256:
        _fail_or_quarantine_upload(
            session_factory,
            settings,
            upload_id=upload_id,
            job_run_id=job_run_id,
            new_status="failed",
            object_state="aborted",
            failure_code="hash_mismatch",
            quarantine=False,
            request_id=request_id,
            logger=logger,
        )
        return

    detected_mime = await asyncio.to_thread(sniff_mime_type, part_path, reserved_name)

    # Step 2: Transition to scanning & run local offline malware scanner
    now = utc_now_iso()
    with write_transaction(session_factory) as db:
        db.execute(
            update(Upload)
            .where(Upload.id == upload_id)
            .values(status="scanning", computed_sha256=computed_sha, updated_at=now)
        )
        db.execute(update(Job).where(Job.run_id == job_run_id).values(heartbeat_at=now, updated_at=now))

    scan_res = await scan_file(settings, part_path)
    if scan_res.verdict != "clean":
        _fail_or_quarantine_upload(
            session_factory,
            settings,
            upload_id=upload_id,
            job_run_id=job_run_id,
            new_status="quarantined",
            object_state="quarantined",
            failure_code=scan_res.code,
            quarantine=True,
            request_id=request_id,
            logger=logger,
        )
        return

    # Step 3: Persist prepared publish operation intent and recheck rights before rename
    op_id = str(uuid.uuid4())
    now = utc_now_iso()
    with write_transaction(session_factory) as db:
        owner = db.execute(select(User).where(User.id == owner_id)).scalar_one_or_none()
        if owner is None or owner.active != 1 or owner.deleted_at is not None:
            _mark_revoked = True
        else:
            acc = resolve_folder_access(db, owner, parent_id)
            _mark_revoked = not (acc.exists_active and acc.can_write)
        pending_node = (
            db.execute(select(Node).where(Node.id == node_id, Node.state == "pending")).scalar_one_or_none()
            if node_id
            else None
        )
        if _mark_revoked or pending_node is None:
            fail_now = utc_now_iso()
            db.execute(
                update(Upload)
                .where(Upload.id == upload_id)
                .values(status="failed", failure_code="permission_revoked", node_id=None, updated_at=fail_now)
            )
            if pending_node is not None:
                db.execute(delete(Node).where(Node.id == pending_node.id, Node.state == "pending"))
            db.execute(update(StorageObject).where(StorageObject.id == object_id).values(state="aborted"))
            db.execute(
                update(Job)
                .where(Job.run_id == job_run_id)
                .values(status="failed", finished_at=fail_now, updated_at=fail_now, error_code="permission_revoked")
            )
            part_path.unlink(missing_ok=True)
            return

        pending_rev = pending_node.revision
        db.add(
            Operation(
                id=op_id,
                kind="publish_upload",
                target_id=upload_id,
                phase="prepared",
                expected_sha256=computed_sha,
                expected_bytes=actual_bytes,
                payload_json=json.dumps(
                    {
                        "object_id": object_id,
                        "node_id": node_id,
                        "detected_mime": detected_mime,
                        "pending_revision": pending_rev,
                    },
                    separators=(",", ":"),
                ),
                created_at=now,
                updated_at=now,
            )
        )
        db.execute(update(Upload).where(Upload.id == upload_id).values(status="publishing", updated_at=now))

    # Step 4: No-clobber same-volume atomic publish
    dst_object = derive_object_path(settings.objects_dir, object_id)
    with write_transaction(session_factory) as db:
        db.execute(update(Operation).where(Operation.id == op_id).values(phase="executing", updated_at=utc_now_iso()))
    try:
        await asyncio.to_thread(
            atomic_publish_no_clobber, part_path, dst_object, storage_root=settings.cc_storage_root
        )
    except Exception:
        err_now = utc_now_iso()
        with write_transaction(session_factory) as db:
            db.execute(
                update(Operation)
                .where(Operation.id == op_id)
                .values(phase="needs_review", last_error_code="publish_rename_failed", updated_at=err_now)
            )
            db.execute(
                update(Upload)
                .where(Upload.id == upload_id)
                .values(status="needs_review", failure_code="publish_rename_failed", updated_at=err_now)
            )
            db.execute(
                update(Job)
                .where(Job.run_id == job_run_id)
                .values(status="needs_review", finished_at=err_now, updated_at=err_now, error_code="publish_rename_failed")
            )
        return

    # Step 5: Final transactional recheck & atomic commit (invisible pending -> active)
    done_now = utc_now_iso()
    with write_transaction(session_factory) as db:
        owner = db.execute(select(User).where(User.id == owner_id)).scalar_one_or_none()
        still_allowed = False
        if owner is not None and owner.active == 1 and owner.deleted_at is None:
            acc = resolve_folder_access(db, owner, parent_id)
            still_allowed = acc.exists_active and acc.can_write
        pending_node = db.execute(
            select(Node).where(Node.id == node_id, Node.state == "pending", Node.revision == pending_rev)
        ).scalar_one_or_none()

        if not still_allowed or pending_node is None:
            # Object is already published on disk; never silently delete -> hold for admin review
            db.execute(
                update(Operation)
                .where(Operation.id == op_id)
                .values(phase="needs_review", last_error_code="revoked_at_commit", updated_at=done_now)
            )
            db.execute(
                update(Upload)
                .where(Upload.id == upload_id)
                .values(status="needs_review", failure_code="revoked_at_commit", updated_at=done_now)
            )
            db.execute(
                update(Job)
                .where(Job.run_id == job_run_id)
                .values(status="needs_review", finished_at=done_now, updated_at=done_now, error_code="revoked_at_commit")
            )
            return

        db.execute(
            update(StorageObject)
            .where(StorageObject.id == object_id)
            .values(
                byte_count=actual_bytes,
                sha256=computed_sha,
                detected_mime=detected_mime,
                state="ready",
                verified_at=done_now,
            )
        )
        pending_node.state = "active"
        pending_node.revision += 1
        pending_node.modified_at = done_now
        db.add(pending_node)

        db.execute(
            update(Upload)
            .where(Upload.id == upload_id)
            .values(
                status="completed",
                computed_sha256=computed_sha,
                completed_at=done_now,
                updated_at=done_now,
            )
        )
        db.execute(
            update(Operation)
            .where(Operation.id == op_id)
            .values(phase="completed", completed_at=done_now, updated_at=done_now)
        )
        db.execute(
            update(Job)
            .where(Job.run_id == job_run_id)
            .values(
                status="succeeded",
                finished_at=done_now,
                last_success_at=done_now,
                updated_at=done_now,
            )
        )
        record_audit_event(
            db,
            action="upload.complete",
            result="success",
            actor_id=owner_id,
            target_type="node",
            target_id=pending_node.id,
            bytes_count=actual_bytes,
            request_id=request_id,
            context={"upload_id": upload_id, "sha256": computed_sha, "detected_mime": detected_mime},
            logger=logger,
        )
    locks.release(upload_id)


def parse_single_byte_range(range_header: str, total_size: int) -> tuple[int, int]:
    """Parse single RFC 9110 byte range; reject multi-range or unsatisfiable ranges with TransferError(416)."""
    if "," in range_header:
        raise TransferError(416, "range_not_satisfiable", "Multiple byte ranges are not supported.")
    m = _SINGLE_RANGE_RE.match(range_header.strip())
    if not m or total_size <= 0:
        raise TransferError(416, "range_not_satisfiable", "Requested byte range cannot be satisfied.")
    start_s, end_s = m.group(1), m.group(2)
    if not start_s and not end_s:
        raise TransferError(416, "range_not_satisfiable", "Requested byte range cannot be satisfied.")
    if not start_s:
        # Suffix range: bytes=-N
        suffix = int(end_s)
        if suffix <= 0:
            raise TransferError(416, "range_not_satisfiable", "Requested byte range cannot be satisfied.")
        start = max(0, total_size - suffix)
        end = total_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else (total_size - 1)
        if start >= total_size or start > end:
            raise TransferError(416, "range_not_satisfiable", "Requested byte range cannot be satisfied.")
        end = min(end, total_size - 1)
    return start, end
