/**
 * Clean TypeScript aliases directly referencing the OpenAPI-generated contract (`./generated.ts`).
 * Run `npm run gen:api` whenever `docs/openapi.yaml` changes to detect drift at compile time.
 */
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
export type AdminDeviceResponse = Schemas["AdminDeviceResponse"];
export type BackupRunItem = Schemas["BackupRunItem"];
export type AdminBackupsResponse = Schemas["AdminBackupsResponse"];
export type JobItem = Schemas["JobItem"];
export type AdminJobsResponse = Schemas["AdminJobsResponse"];

export type NodeSortOption =
  | "name_asc"
  | "name_desc"
  | "modified_desc"
  | "modified_asc"
  | "size_desc"
  | "size_asc";
