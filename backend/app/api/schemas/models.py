"""Strict Pydantic v2 schemas (`extra='forbid'`) matching docs/openapi.yaml."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.security.passwords import normalize_email

CapabilityStr = Literal["NONE", "R", "W", "RW"]
PositiveCapabilityStr = Literal["R", "W", "RW"]
RoleStr = Literal["admin", "user"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=False)


# --- Auth & MFA ---
class LoginRequest(StrictModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        display, _ = normalize_email(v)
        return display


class VerifyChallengeRequest(StrictModel):
    code: str = Field(min_length=6, max_length=32)


class ChangePasswordRequest(StrictModel):
    current_password: str | None = Field(default=None, min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


class ReauthRequest(StrictModel):
    password: str = Field(min_length=1, max_length=1024)
    totp_code: str | None = Field(default=None, min_length=6, max_length=32)


class UserProfile(StrictModel):
    id: str
    email: str
    role: RoleStr
    capability_mask: CapabilityStr
    totp_enabled: bool
    must_change: bool


class SessionSummary(StrictModel):
    id: str
    idle_expires_at: str
    absolute_expires_at: str
    reauth_valid_until: str


class AuthenticatedResponse(StrictModel):
    status: Literal["authenticated"] = "authenticated"
    csrf_token: str
    user: UserProfile
    session: SessionSummary


class ChallengeRequiredResponse(StrictModel):
    status: Literal["challenge_required"] = "challenge_required"
    next_step: Literal["totp_verify", "password_change"]
    csrf_token: str
    expires_at: str


class AuthMeResponse(StrictModel):
    user: UserProfile
    session: SessionSummary


class CsrfResponse(StrictModel):
    csrf_token: str


class TotpEnrollResponse(StrictModel):
    factor_id: str
    otpauth_uri: str
    secret_base32: str
    digits: Literal[6] = 6
    period_seconds: Literal[30] = 30
    algorithm: Literal["SHA1"] = "SHA1"


class TotpConfirmRequest(StrictModel):
    factor_id: str
    code: str = Field(pattern=r"^\d{6}$")


class TotpConfirmResponse(StrictModel):
    totp_enabled: Literal[True] = True
    recovery_codes: list[str]


class RecoveryCodesResponse(StrictModel):
    recovery_codes: list[str]


# --- Admin Users & Grants ---
class AdminUserRecord(StrictModel):
    id: str
    email: str
    role: RoleStr
    capability_mask: CapabilityStr
    quota_bytes: int | None
    active: bool
    must_change: bool
    totp_enabled: bool
    created_at: str
    deleted_at: str | None


class UserListResponse(StrictModel):
    items: list[AdminUserRecord]
    next_cursor: str | None


class CreateUserRequest(StrictModel):
    email: str = Field(min_length=3, max_length=320)
    temporary_password: str = Field(min_length=12, max_length=1024)
    role: RoleStr
    capability_mask: PositiveCapabilityStr
    quota_bytes: int | None = Field(default=None, ge=0)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        display, _ = normalize_email(v)
        return display


class UpdateUserRequest(StrictModel):
    role: RoleStr | None = None
    capability_mask: CapabilityStr | None = None
    active: bool | None = None
    quota_bytes: int | None = Field(default=None, ge=0)


class ResetPasswordRequest(StrictModel):
    temporary_password: str = Field(min_length=12, max_length=1024)


class GrantInput(StrictModel):
    folder_id: str
    mask: CapabilityStr
    entry_type: Literal["personal", "shared", "override"]


class GrantView(StrictModel):
    folder_id: str
    folder_name: str
    folder_path_for_admin: str
    explicit_mask: CapabilityStr
    effective_mask: CapabilityStr
    entry_type: Literal["personal", "shared", "override"]
    changed_at: str


class UserGrantsResponse(StrictModel):
    user_id: str
    capability_mask: CapabilityStr
    grants: list[GrantView]


class PutUserGrantsRequest(StrictModel):
    grants: list[GrantInput]


class AdminSessionItem(StrictModel):
    id: str
    created_at: str
    last_interaction_at: str
    idle_expires_at: str
    absolute_expires_at: str
    created_ip: str | None


class SessionListResponse(StrictModel):
    items: list[AdminSessionItem]


# --- Browse & Nodes ---
class RootEntry(StrictModel):
    id: str
    name: str
    entry_type: Literal["personal", "shared"]
    effective_mask: PositiveCapabilityStr


class RootsResponse(StrictModel):
    personal: list[RootEntry]
    shared: list[RootEntry]


class BreadcrumbItem(StrictModel):
    id: str
    name: str


class NodeSummary(StrictModel):
    id: str
    parent_id: str | None
    kind: Literal["folder", "file"]
    name: str
    revision: int
    effective_mask: Literal["R", "RW"]
    byte_count: int | None
    detected_mime: str | None
    sha256: str | None = None
    created_at: str
    modified_at: str


class NodeDetailResponse(StrictModel):
    node: NodeSummary
    breadcrumbs: list[BreadcrumbItem]


class NodeListResponse(StrictModel):
    breadcrumbs: list[BreadcrumbItem]
    items: list[NodeSummary]
    next_cursor: str | None


class RecentListResponse(StrictModel):
    items: list[NodeSummary]
    next_cursor: str | None


class CreateFolderRequest(StrictModel):
    parent_id: str
    name: str = Field(min_length=1, max_length=255)


class CreateFolderResponse(StrictModel):
    id: str
    parent_id: str
    kind: Literal["folder"] = "folder"
    name: str
    blind_submission: bool
    revision: int | None
    created_at: str


class BulkTransferRequest(StrictModel):
    node_ids: list[str] = Field(min_length=1, max_length=200)
    destination_parent_id: str = Field(min_length=1, max_length=1024)


class BulkNodeIdsRequest(StrictModel):
    node_ids: list[str] = Field(min_length=1, max_length=200)


class BulkNodesResponse(StrictModel):
    items: list[NodeSummary]


class ZipDownloadRequest(StrictModel):
    node_ids: list[str] = Field(min_length=1, max_length=200)
    filename: str | None = Field(default=None, max_length=180)


class SaveTextRequest(StrictModel):
    content: str = Field(max_length=2_100_000)


class AdminLogsResponse(StrictModel):
    source: Literal["api", "caddy", "audit"]
    lines: list[str]
    file_size_bytes: int


class StoreCheckResponse(StrictModel):
    ok: bool
    sqlite_integrity: str
    state_ok: bool
    objects_ok: bool
    filesystem: str | None
    wal_size_bytes: int
    checked_at: str


class RenameNodeRequest(StrictModel):
    name: str = Field(min_length=1, max_length=255)


# --- Transfers ---
class CreateUploadRequest(StrictModel):
    parent_id: str
    name: str = Field(min_length=1, max_length=255)
    declared_size: int = Field(ge=0)
    client_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    declared_mime: str | None = Field(default=None, max_length=128)


class UploadStatusResponse(StrictModel):
    id: str
    parent_id: str
    node_id: str | None
    reserved_name: str
    blind_submission: bool
    declared_size: int
    chunk_size: int
    durable_offset: int
    status: Literal[
        "initiated",
        "uploading",
        "completing",
        "scanning",
        "publishing",
        "completed",
        "failed",
        "quarantined",
        "cancelled",
        "expired",
        "needs_review",
    ]
    failure_code: str | None
    expires_at: str
    completed_at: str | None


class UploadPartAckResponse(StrictModel):
    upload_id: str
    durable_offset: int
    declared_size: int
    duplicate_ack: bool


class UploadAcceptedResponse(StrictModel):
    upload_id: str
    job_run_id: str
    status: Literal["completing", "scanning", "publishing"]
    status_url: str


# --- Trash & Recovery ---
class TrashItem(StrictModel):
    id: str
    parent_id: str
    kind: Literal["folder", "file"]
    name: str
    byte_count: int | None
    trashed_at: str
    trashed_by_id: str
    nested_grants_count: int | None


class TrashListResponse(StrictModel):
    items: list[TrashItem]
    next_cursor: str | None


class RestoreTrashRequest(StrictModel):
    new_name: str | None = Field(default=None, min_length=1, max_length=255)


class PurgeConfirmRequest(StrictModel):
    confirm_name: str = Field(min_length=1, max_length=255)


class PurgeAcceptedResponse(StrictModel):
    job_run_id: str
    node_id: str
    status: Literal["queued", "running"]


# --- Operations & Monitoring ---
class PhysicalVolumeMetrics(StrictModel):
    total_bytes: int
    used_bytes: int
    free_bytes: int
    used_percent: float
    min_free_reserve_bytes: int


class StorageResponse(StrictModel):
    physical: PhysicalVolumeMetrics | None
    logical_used_bytes: int
    pending_reserved_bytes: int
    quota_bytes: int | None
    accessible_file_count: int | None
    accessible_folder_count: int | None


class ActivityItem(StrictModel):
    id: str
    actor_id: str | None
    target_type: str | None
    target_id: str | None
    action: str
    result: Literal["success", "denied", "failure", "error"]
    bytes: int | None
    occurred_at: str
    context: dict[str, Any] | None = None


class ActivityListResponse(StrictModel):
    items: list[ActivityItem]
    next_cursor: str | None


class DashboardResponse(StrictModel):
    storage: StorageResponse
    recent_files: list[NodeSummary]
    recent_activity: list[ActivityItem]
    active_uploads: list[UploadStatusResponse]


class HeartbeatResponse(StrictModel):
    status: Literal["connected", "degraded"]
    server_time: str
    state_db: Literal["ok"] = "ok"
    objects_volume: Literal["ok", "unavailable"]
    idle_expires_at: str


class ServiceHealthItem(StrictModel):
    name: str
    label: str
    status: Literal["running", "stopped", "unknown"]


class MountedVolumeItem(StrictModel):
    mountpoint: str
    fstype: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    used_percent: float


class NetworkInterfaceItem(StrictModel):
    name: str
    ipv4: str
    speed_mbps: int
    is_up: bool


class AdminDeviceResponse(StrictModel):
    sampled_at: str
    hostname: str
    os_version: str
    cpu_percent: float
    cpu_per_core: list[float] = Field(default_factory=list)
    cpu_cores_logical: int = 1
    cpu_cores_physical: int | None = None
    cpu_freq_mhz: float | None = None
    memory_total_bytes: int
    memory_used_bytes: int
    memory_available_bytes: int = 0
    memory_percent: float = 0.0
    swap_total_bytes: int = 0
    swap_used_bytes: int = 0
    swap_percent: float = 0.0
    boot_time: str
    uptime_seconds: int = 0
    machine_net_bytes_sent: int
    machine_net_bytes_recv: int
    disk_read_bytes: int = 0
    disk_write_bytes: int = 0
    app_bytes_sent: int
    app_bytes_received: int
    service_status: Literal["running", "stopped", "unknown"]
    services: list[ServiceHealthItem] = Field(default_factory=list)
    volumes: list[MountedVolumeItem] = Field(default_factory=list)
    network_interfaces: list[NetworkInterfaceItem] = Field(default_factory=list)
    active_connections: int = 0
    process_rss_bytes: int = 0
    process_cpu_percent: float = 0.0
    process_threads: int = 0
    process_uptime_seconds: int = 0
    battery_percent: float | None = None
    power_plugged: bool | None = None
    tunnel_ready: bool | None
    smart_status: str | None
    sqlite_version: str
    wal_size_bytes: int


class BackupRunItem(StrictModel):
    run_id: str
    retention_tier: Literal["daily", "weekly", "pre_migration", "manual"]
    status: Literal["running", "verifying", "verified", "failed"]
    snapshot_id: str
    object_count: int | None
    total_bytes: int | None
    sqlite_integrity_ok: bool | None
    sqlite_fk_ok: bool | None
    manifest_verified: bool | None
    started_at: str
    completed_at: str | None
    error_code: str | None


class AdminBackupsResponse(StrictModel):
    last_verified_at: str | None
    backup_age_seconds: int | None
    items: list[BackupRunItem]
    next_cursor: str | None


class JobItem(StrictModel):
    run_id: str
    kind: str
    target_id: str | None
    status: Literal["queued", "running", "succeeded", "failed", "needs_review", "cancelled"]
    attempt: int
    heartbeat_at: str | None
    started_at: str | None
    finished_at: str | None
    error_code: str | None


class AdminJobsResponse(StrictModel):
    needs_review_count: int
    items: list[JobItem]
    next_cursor: str | None
