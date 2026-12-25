import type { components } from "./generated";

export type Schemas = components["schemas"];

export type CapabilityMask = Schemas["CapabilityMask"];
export type UserRole = Schemas["UserRole"];
export type ProblemDetail = Schemas["ProblemDetail"];
export type FieldError = Schemas["FieldError"];

export type LoginRequest = Schemas["LoginRequest"];
export type VerifyChallengeRequest = Schemas["VerifyChallengeRequest"];
export type ChangePasswordRequest = Schemas["ChangePasswordRequest"];
export type ReauthRequest = Schemas["ReauthRequest"];
export type UserProfile = Schemas["UserProfile"];
export type SessionSummary = Schemas["SessionSummary"];
export type AuthenticatedResponse = Schemas["AuthenticatedResponse"];
export type ChallengeRequiredResponse = Schemas["ChallengeRequiredResponse"];
export type AuthMeResponse = Schemas["AuthMeResponse"];
export type CsrfResponse = Schemas["CsrfResponse"];

export type TotpEnrollResponse = Schemas["TotpEnrollResponse"];
export type TotpConfirmRequest = Schemas["TotpConfirmRequest"];
export type TotpConfirmResponse = Schemas["TotpConfirmResponse"];
export type RecoveryCodesResponse = Schemas["RecoveryCodesResponse"];

export type AdminUserRecord = Schemas["AdminUserRecord"];
export type UserListResponse = Schemas["UserListResponse"];
export type CreateUserRequest = Schemas["CreateUserRequest"];
export type UpdateUserRequest = Schemas["UpdateUserRequest"];
export type ResetPasswordRequest = Schemas["ResetPasswordRequest"];
export type GrantInput = Schemas["GrantInput"];
export type GrantView = Schemas["GrantView"];
export type UserGrantsResponse = Schemas["UserGrantsResponse"];
export type PutUserGrantsRequest = Schemas["PutUserGrantsRequest"];
export type AdminSessionItem = Schemas["AdminSessionItem"];
export type SessionListResponse = Schemas["SessionListResponse"];

export type RootEntry = Schemas["RootEntry"];
export type RootsResponse = Schemas["RootsResponse"];
export type BreadcrumbItem = Schemas["BreadcrumbItem"];
export type NodeSummary = Schemas["NodeSummary"];
export type NodeDetailResponse = Schemas["NodeDetailResponse"];
export type NodeListResponse = Schemas["NodeListResponse"];
export type RecentListResponse = Schemas["RecentListResponse"];
export type CreateFolderRequest = Schemas["CreateFolderRequest"];
export type CreateFolderResponse = Schemas["CreateFolderResponse"];
export type RenameNodeRequest = Schemas["RenameNodeRequest"];

export type CreateUploadRequest = Schemas["CreateUploadRequest"];
export type UploadStatusResponse = Schemas["UploadStatusResponse"];
export type UploadPartAckResponse = Schemas["UploadPartAckResponse"];
export type UploadAcceptedResponse = Schemas["UploadAcceptedResponse"];

export type TrashItem = Schemas["TrashItem"];
export type TrashListResponse = Schemas["TrashListResponse"];
export type RestoreTrashRequest = Schemas["RestoreTrashRequest"];
export type PurgeConfirmRequest = Schemas["PurgeConfirmRequest"];
export type PurgeAcceptedResponse = Schemas["PurgeAcceptedResponse"];

export type PhysicalVolumeMetrics = Schemas["PhysicalVolumeMetrics"];
export type StorageResponse = Schemas["StorageResponse"];
export type DashboardResponse = Schemas["DashboardResponse"];
export type HeartbeatResponse = Schemas["HeartbeatResponse"];
export type ActivityItem = Schemas["ActivityItem"];
export type ActivityListResponse = Schemas["ActivityListResponse"];
export type BackupRunItem = Schemas["BackupRunItem"];
export type AdminBackupsResponse = Schemas["AdminBackupsResponse"];
export type JobItem = Schemas["JobItem"];
export type AdminJobsResponse = Schemas["AdminJobsResponse"];

export interface ServiceHealthItem {
  name: string;
  label: string;
  status: "running" | "stopped" | "unknown";
}

export interface MountedVolumeItem {
  mountpoint: string;
  fstype: string;
  total_bytes: number;
  used_bytes: number;
  free_bytes: number;
  used_percent: number;
}

export interface NetworkInterfaceItem {
  name: string;
  ipv4: string;
  speed_mbps: number;
  is_up: boolean;
}

export type AdminDeviceResponse = Schemas["AdminDeviceResponse"] & {
  cpu_per_core?: number[];
  cpu_cores_logical?: number;
  cpu_cores_physical?: number | null;
  cpu_freq_mhz?: number | null;
  memory_available_bytes?: number;
  memory_percent?: number;
  swap_total_bytes?: number;
  swap_used_bytes?: number;
  swap_percent?: number;
  uptime_seconds?: number;
  disk_read_bytes?: number;
  disk_write_bytes?: number;
  services?: ServiceHealthItem[];
  volumes?: MountedVolumeItem[];
  network_interfaces?: NetworkInterfaceItem[];
  active_connections?: number;
  process_rss_bytes?: number;
  process_cpu_percent?: number;
  process_threads?: number;
  process_uptime_seconds?: number;
  battery_percent?: number | null;
  power_plugged?: boolean | null;
};

export interface ShareLinkItem {
  token: string;
  url: string;
  node_id: string;
  name: string;
  kind: "folder" | "file";
  expires_at: string;
  has_password: boolean;
  created_at: string;
}

export interface ShareListResponse {
  items: ShareLinkItem[];
}

export interface PublicShareMetaResponse {
  token: string;
  name: string;
  kind: "folder" | "file";
  byte_count: number | null;
  detected_mime: string | null;
  expires_at: string;
  password_required: boolean;
  unlocked: boolean;
}

export interface UnlockShareResponse {
  access_token: string;
  expires_at: string;
}

export interface AdminLogsResponse {
  source: "api" | "caddy" | "audit";
  lines: string[];
  file_size_bytes: number;
}

export interface StoreCheckResponse {
  ok: boolean;
  sqlite_integrity: string;
  state_ok: boolean;
  objects_ok: boolean;
  filesystem: string | null;
  wal_size_bytes: number;
  checked_at: string;
}

export interface BulkNodesResponse {
  items: NodeSummary[];
}

export type NodeSortOption =
  | "name_asc"
  | "name_desc"
  | "modified_desc"
  | "modified_asc"
  | "size_desc"
  | "size_asc";
