"""SQLAlchemy 2.0 ORM models matching docs/schema.md 1-to-1."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Integer,
    LargeBinary,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now_iso() -> str:
    """Return canonical UTC ISO-8601 timestamp with microsecond precision (sortable as TEXT)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_utc_iso(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    email_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    capability_mask: Mapped[int] = mapped_column(Integer, nullable=False)
    quota_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    must_change: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    auth_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    deleted_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class SessionRecord(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    token_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    auth_version: Mapped[int] = mapped_column(Integer, nullable=False)
    csrf_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    last_interaction_at: Mapped[str] = mapped_column(Text, nullable=False)
    reauth_at: Mapped[str] = mapped_column(Text, nullable=False)
    idle_expires_at: Mapped[str] = mapped_column(Text, nullable=False)
    absolute_expires_at: Mapped[str] = mapped_column(Text, nullable=False)
    revoked_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_ip: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_agent_hash: Mapped[str | None] = mapped_column(Text, nullable=True)


class Challenge(Base):
    __tablename__ = "challenges"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    token_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    mfa_completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    auth_version: Mapped[int] = mapped_column(Integer, nullable=False)
    csrf_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[str] = mapped_column(Text, nullable=False)
    consumed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoked_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class TotpFactor(Base):
    __tablename__ = "totp_factors"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    encrypted_seed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False)
    digits: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    period_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    algorithm: Mapped[str] = mapped_column(Text, nullable=False, default="SHA1")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    confirmed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    disabled_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_used_step: Mapped[int | None] = mapped_column(Integer, nullable=True)


class RecoveryCode(Base):
    __tablename__ = "recovery_codes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    batch_id: Mapped[str] = mapped_column(Text, nullable=False)
    code_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    code_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    used_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoked_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class StorageObject(Base):
    __tablename__ = "objects"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    byte_count: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    detected_mime: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    verified_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    purged_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(Text, ForeignKey("nodes.id", ondelete="RESTRICT"), nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    creator_id: Mapped[str | None] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    object_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("objects.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    state: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    depth: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    modified_at: Mapped[str] = mapped_column(Text, nullable=False)
    trashed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    trashed_by: Mapped[str | None] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)


class Grant(Base):
    __tablename__ = "grants"

    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    folder_id: Mapped[str] = mapped_column(Text, ForeignKey("nodes.id", ondelete="RESTRICT"), primary_key=True)
    mask: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_type: Mapped[str] = mapped_column(Text, nullable=False)
    changed_by: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    changed_at: Mapped[str] = mapped_column(Text, nullable=False)


class Upload(Base):
    __tablename__ = "uploads"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    parent_id: Mapped[str] = mapped_column(Text, ForeignKey("nodes.id", ondelete="RESTRICT"), nullable=False)
    node_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("nodes.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    object_id: Mapped[str] = mapped_column(
        Text, ForeignKey("objects.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    reserved_name: Mapped[str] = mapped_column(Text, nullable=False)
    reserved_name_key: Mapped[str] = mapped_column(Text, nullable=False)
    blind_submission: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    declared_size: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False)
    durable_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    client_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    computed_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    declared_mime: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    failure_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[str] = mapped_column(Text, nullable=False)
    completed_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class UploadPart(Base):
    __tablename__ = "upload_parts"

    upload_id: Mapped[str] = mapped_column(Text, ForeignKey("uploads.id", ondelete="RESTRICT"), primary_key=True)
    offset: Mapped[int] = mapped_column(Integer, primary_key=True)
    byte_length: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[str] = mapped_column(Text, nullable=False)


class Operation(Base):
    __tablename__ = "operations"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str] = mapped_column(Text, nullable=False)
    phase: Mapped[str] = mapped_column(Text, nullable=False)
    expected_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retries: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
    completed_at: Mapped[str | None] = mapped_column(Text, nullable=True)


class AuditEvent(Base):
    __tablename__ = "events"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    actor_id: Mapped[str | None] = mapped_column(Text, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    target_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    result: Mapped[str] = mapped_column(Text, nullable=False)
    bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    occurred_at: Mapped[str] = mapped_column(Text, nullable=False)
    request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    context_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class Job(Base):
    __tablename__ = "jobs"

    run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    heartbeat_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_success_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)


class BackupRun(Base):
    __tablename__ = "backup_runs"

    run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    job_run_id: Mapped[str | None] = mapped_column(Text, ForeignKey("jobs.run_id", ondelete="RESTRICT"), nullable=True)
    retention_tier: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    backup_volume_guid: Mapped[str] = mapped_column(Text, nullable=False)
    object_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sqlite_integrity_ok: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sqlite_fk_ok: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manifest_verified: Mapped[int | None] = mapped_column(Integer, nullable=True)
    key_versions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str] = mapped_column(Text, nullable=False)
    completed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class StoreMetadata(Base):
    __tablename__ = "store_metadata"
    __table_args__ = (CheckConstraint("id = 1"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_uuid: Mapped[str] = mapped_column(Text, nullable=False)
    volume_guid: Mapped[str] = mapped_column(Text, nullable=False)
    initialized_at: Mapped[str] = mapped_column(Text, nullable=False)
    last_reconciled_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    purge_blocked_by_backup_run_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("backup_runs.run_id", ondelete="RESTRICT"), nullable=True
    )


class AuthRateLimit(Base):
    __tablename__ = "auth_rate_limits"

    scope: Mapped[str] = mapped_column(Text, primary_key=True)
    bucket_key: Mapped[str] = mapped_column(Text, primary_key=True)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    window_started_at: Mapped[str] = mapped_column(Text, nullable=False)
    locked_until: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)
