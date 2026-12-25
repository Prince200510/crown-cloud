import type {
  ActivityListResponse,
  AdminBackupsResponse,
  AdminDeviceResponse,
  AdminJobsResponse,
  AdminLogsResponse,
  AdminUserRecord,
  AuthenticatedResponse,
  AuthMeResponse,
  BulkNodesResponse,
  ChallengeRequiredResponse,
  ChangePasswordRequest,
  CreateFolderRequest,
  CreateFolderResponse,
  CreateUploadRequest,
  CreateUserRequest,
  CsrfResponse,
  DashboardResponse,
  HeartbeatResponse,
  LoginRequest,
  NodeDetailResponse,
  NodeListResponse,
  NodeSortOption,
  NodeSummary,
  ProblemDetail,
  PublicShareMetaResponse,
  PurgeAcceptedResponse,
  PurgeConfirmRequest,
  PutUserGrantsRequest,
  ReauthRequest,
  RecentListResponse,
  RecoveryCodesResponse,
  RenameNodeRequest,
  ResetPasswordRequest,
  RestoreTrashRequest,
  RootsResponse,
  SessionListResponse,
  ShareLinkItem,
  ShareListResponse,
  StorageResponse,
  StoreCheckResponse,
  TotpConfirmRequest,
  TotpConfirmResponse,
  TotpEnrollResponse,
  TrashListResponse,
  UnlockShareResponse,
  UpdateUserRequest,
  UploadAcceptedResponse,
  UploadStatusResponse,
  UserGrantsResponse,
  UserListResponse,
  VerifyChallengeRequest,
} from "./types";

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || "/api/v1";
export const API_BASE_URL = RAW_BASE.replace(/\/+$/, "");

let memoryCsrfToken: string | null = null;
let onUnauthorizedHandler: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  memoryCsrfToken = token;
}

export function getCsrfToken(): string | null {
  return memoryCsrfToken;
}

export function registerUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorizedHandler = handler;
}

export class ApiError extends Error {
  public readonly status: number;
  public readonly code: string;
  public readonly detail: string;
  public readonly requestId?: string;
  public readonly errors?: ProblemDetail["errors"];
  public readonly retryAfter?: number;

  constructor(problem: {
    status: number;
    code: string;
    detail: string;
    requestId?: string;
    errors?: ProblemDetail["errors"];
    retryAfter?: number;
  }) {
    super(problem.detail);
    this.name = "ApiError";
    this.status = problem.status;
    this.code = problem.code;
    this.detail = problem.detail;
    this.requestId = problem.requestId;
    this.errors = problem.errors;
    this.retryAfter = problem.retryAfter;
  }
}

interface RequestOptions {
  method?: "GET" | "HEAD" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  headers?: Record<string, string>;
  csrf?: boolean;
  csrfOverride?: string | null;
  skipAuthRedirect?: boolean;
  signal?: AbortSignal;
}

async function parseError(resp: Response): Promise<ApiError> {
  const retryHeader = resp.headers.get("Retry-After");
  const retryAfter = retryHeader && /^\d+$/.test(retryHeader) ? Number(retryHeader) : undefined;
  try {
    const data = (await resp.json()) as Partial<ProblemDetail>;
    return new ApiError({
      status: data.status ?? resp.status,
      code: data.code ?? "http_error",
      detail: data.detail ?? resp.statusText ?? "Request failed.",
      requestId: data.request_id,
      errors: data.errors,
      retryAfter,
    });
  } catch {
    return new ApiError({
      status: resp.status,
      code: "http_error",
      detail: resp.statusText || "Request failed.",
      retryAfter,
    });
  }
}

export async function apiRequest<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const method = opts.method ?? "GET";
  const headers: Record<string, string> = { ...(opts.headers ?? {}) };

  if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (opts.csrf) {
    const token = opts.csrfOverride !== undefined ? opts.csrfOverride : memoryCsrfToken;
    if (token) {
      headers["X-CSRF-Token"] = token;
    }
  }

  let resp: Response;
  try {
    resp = await fetch(`${API_BASE_URL}${path}`, {
      method,
      credentials: "include",
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    });
  } catch {
    throw new ApiError({
      status: 0,
      code: "network_error",
      detail: "Unable to reach CrownCloud API. Check network connectivity.",
    });
  }

  if (!resp.ok) {
    const err = await parseError(resp);
    if (err.status === 401 && !opts.skipAuthRedirect && onUnauthorizedHandler) {
      setCsrfToken(null);
      onUnauthorizedHandler();
    }
    throw err;
  }

  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}

export async function downloadZipBundle(nodeIds: string[], filename = "CrownCloud-Archive.zip"): Promise<void> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (memoryCsrfToken) {
    headers["X-CSRF-Token"] = memoryCsrfToken;
  }
  const resp = await fetch(`${API_BASE_URL}/files/zip`, {
    method: "POST",
    credentials: "include",
    headers,
    body: JSON.stringify({ node_ids: nodeIds, filename }),
  });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename.toLowerCase().endsWith(".zip") ? filename : `${filename}.zip`;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

export const api = {
  login(body: LoginRequest) {
    return apiRequest<AuthenticatedResponse | ChallengeRequiredResponse>("/auth/login", {
      method: "POST",
      body,
      skipAuthRedirect: true,
    });
  },
  verifyChallenge(body: VerifyChallengeRequest, challengeCsrf: string) {
    return apiRequest<AuthenticatedResponse | ChallengeRequiredResponse>("/auth/verify", {
      method: "POST",
      body,
      csrf: true,
      csrfOverride: challengeCsrf,
      skipAuthRedirect: true,
    });
  },
  changePassword(body: ChangePasswordRequest, csrfOverride?: string | null) {
    return apiRequest<AuthenticatedResponse>("/auth/change-password", {
      method: "POST",
      body,
      csrf: true,
      csrfOverride,
      skipAuthRedirect: Boolean(csrfOverride),
    });
  },
  logout() {
    return apiRequest<void>("/auth/logout", { method: "POST", csrf: true, skipAuthRedirect: true });
  },
  reauth(body: ReauthRequest) {
    return apiRequest<AuthenticatedResponse>("/auth/reauth", {
      method: "POST",
      body,
      csrf: true,
      skipAuthRedirect: true,
    });
  },
  me() {
    return apiRequest<AuthMeResponse>("/auth/me", { skipAuthRedirect: true });
  },
  csrf() {
    return apiRequest<CsrfResponse>("/auth/csrf", { skipAuthRedirect: true });
  },

  totpEnroll() {
    return apiRequest<TotpEnrollResponse>("/auth/totp/enroll", { method: "POST", csrf: true });
  },
  totpConfirm(body: TotpConfirmRequest) {
    return apiRequest<TotpConfirmResponse>("/auth/totp/confirm", { method: "POST", body, csrf: true });
  },
  totpDisable() {
    return apiRequest<void>("/auth/totp/disable", { method: "POST", csrf: true });
  },
  rotateRecoveryCodes() {
    return apiRequest<RecoveryCodesResponse>("/auth/recovery-codes/rotate", { method: "POST", csrf: true });
  },

  listUsers(includeDeleted = false, cursor?: string) {
    const qs = new URLSearchParams({ include_deleted: String(includeDeleted) });
    if (cursor) qs.set("cursor", cursor);
    return apiRequest<UserListResponse>(`/users?${qs.toString()}`);
  },
  createUser(body: CreateUserRequest) {
    return apiRequest<AdminUserRecord>("/users", { method: "POST", body, csrf: true });
  },
  updateUser(id: string, body: UpdateUserRequest) {
    return apiRequest<AdminUserRecord>(`/users/${encodeURIComponent(id)}`, { method: "PATCH", body, csrf: true });
  },
  deleteUser(id: string) {
    return apiRequest<void>(`/users/${encodeURIComponent(id)}`, { method: "DELETE", csrf: true });
  },
  resetUserPassword(id: string, body: ResetPasswordRequest) {
    return apiRequest<void>(`/users/${encodeURIComponent(id)}/reset-password`, {
      method: "POST",
      body,
      csrf: true,
    });
  },
  getUserGrants(id: string) {
    return apiRequest<UserGrantsResponse>(`/users/${encodeURIComponent(id)}/grants`);
  },
  putUserGrants(id: string, body: PutUserGrantsRequest) {
    return apiRequest<UserGrantsResponse>(`/users/${encodeURIComponent(id)}/grants`, {
      method: "PUT",
      body,
      csrf: true,
    });
  },
  listUserSessions(id: string) {
    return apiRequest<SessionListResponse>(`/users/${encodeURIComponent(id)}/sessions`);
  },
  revokeUserSessions(id: string) {
    return apiRequest<void>(`/users/${encodeURIComponent(id)}/sessions`, { method: "DELETE", csrf: true });
  },

  listRoots() {
    return apiRequest<RootsResponse>("/roots");
  },
  listNodes(params: { parent?: string; q?: string; sort?: NodeSortOption; cursor?: string; limit?: number }) {
    const qs = new URLSearchParams();
    if (params.parent) qs.set("parent", params.parent);
    if (params.q) qs.set("q", params.q);
    if (params.sort) qs.set("sort", params.sort);
    if (params.cursor) qs.set("cursor", params.cursor);
    if (params.limit) qs.set("limit", String(params.limit));
    return apiRequest<NodeListResponse>(`/nodes?${qs.toString()}`);
  },
  getNode(id: string) {
    return apiRequest<NodeDetailResponse>(`/nodes/${encodeURIComponent(id)}`);
  },
  listRecent(cursor?: string) {
    const qs = new URLSearchParams();
    if (cursor) qs.set("cursor", cursor);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiRequest<RecentListResponse>(`/recent${suffix}`);
  },
  createFolder(body: CreateFolderRequest) {
    return apiRequest<CreateFolderResponse>("/folders", { method: "POST", body, csrf: true });
  },
  renameNode(id: string, revision: number, body: RenameNodeRequest) {
    return apiRequest<NodeSummary>(`/nodes/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body,
      csrf: true,
      headers: { "If-Match": `"rev-${revision}"` },
    });
  },
  trashNode(id: string) {
    return apiRequest<void>(`/nodes/${encodeURIComponent(id)}`, { method: "DELETE", csrf: true });
  },
  moveNodes(nodeIds: string[], destinationParentId: string) {
    return apiRequest<BulkNodesResponse>("/nodes/move", {
      method: "POST",
      body: { node_ids: nodeIds, destination_parent_id: destinationParentId },
      csrf: true,
    });
  },
  copyNodes(nodeIds: string[], destinationParentId: string) {
    return apiRequest<BulkNodesResponse>("/nodes/copy", {
      method: "POST",
      body: { node_ids: nodeIds, destination_parent_id: destinationParentId },
      csrf: true,
    });
  },
  bulkTrashNodes(nodeIds: string[]) {
    return apiRequest<void>("/nodes/bulk-trash", {
      method: "POST",
      body: { node_ids: nodeIds },
      csrf: true,
    });
  },
  saveFileText(id: string, content: string) {
    return apiRequest<NodeSummary>(`/files/${encodeURIComponent(id)}/text`, {
      method: "PUT",
      body: { content },
      csrf: true,
    });
  },

  createShare(body: { node_id: string; expires_hours: number; password?: string | null }) {
    return apiRequest<ShareLinkItem>("/shares", { method: "POST", body, csrf: true });
  },
  listShares() {
    return apiRequest<ShareListResponse>("/shares");
  },
  revokeShare(token: string) {
    return apiRequest<void>(`/shares/${encodeURIComponent(token)}`, { method: "DELETE", csrf: true });
  },
  getPublicShare(token: string, access?: string | null) {
    const qs = access ? `?access=${encodeURIComponent(access)}` : "";
    return apiRequest<PublicShareMetaResponse>(`/public/shares/${encodeURIComponent(token)}${qs}`, {
      skipAuthRedirect: true,
    });
  },
  unlockPublicShare(token: string, password: string) {
    return apiRequest<UnlockShareResponse>(`/public/shares/${encodeURIComponent(token)}/unlock`, {
      method: "POST",
      body: { password },
      skipAuthRedirect: true,
    });
  },
  publicShareDownloadUrl(token: string, access?: string | null, inline = false): string {
    const qs = new URLSearchParams();
    if (access) qs.set("access", access);
    if (inline) qs.set("inline", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return `${API_BASE_URL}/public/shares/${encodeURIComponent(token)}/download${suffix}`;
  },

  createUpload(body: CreateUploadRequest, idempotencyKey: string) {
    return apiRequest<UploadStatusResponse>("/uploads", {
      method: "POST",
      body,
      csrf: true,
      headers: { "Idempotency-Key": idempotencyKey },
    });
  },
  getUploadStatus(id: string) {
    return apiRequest<UploadStatusResponse>(`/uploads/${encodeURIComponent(id)}`);
  },
  cancelUpload(id: string) {
    return apiRequest<void>(`/uploads/${encodeURIComponent(id)}`, { method: "DELETE", csrf: true });
  },
  completeUpload(id: string) {
    return apiRequest<UploadAcceptedResponse>(`/uploads/${encodeURIComponent(id)}/complete`, {
      method: "POST",
      csrf: true,
    });
  },

  listTrash(cursor?: string) {
    const qs = new URLSearchParams();
    if (cursor) qs.set("cursor", cursor);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiRequest<TrashListResponse>(`/trash${suffix}`);
  },
  restoreTrash(id: string, body?: RestoreTrashRequest) {
    return apiRequest<NodeSummary>(`/trash/${encodeURIComponent(id)}/restore`, {
      method: "POST",
      body: body ?? {},
      csrf: true,
    });
  },
  purgeTrash(id: string, body: PurgeConfirmRequest) {
    return apiRequest<PurgeAcceptedResponse>(`/trash/${encodeURIComponent(id)}`, {
      method: "DELETE",
      body,
      csrf: true,
    });
  },

  dashboard() {
    return apiRequest<DashboardResponse>("/dashboard");
  },
  storage() {
    return apiRequest<StorageResponse>("/storage");
  },
  heartbeat(signal?: AbortSignal) {
    return apiRequest<HeartbeatResponse>("/heartbeat", { skipAuthRedirect: true, signal });
  },
  activity(params?: { action?: string; actor_id?: string; cursor?: string }) {
    const qs = new URLSearchParams();
    if (params?.action) qs.set("action", params.action);
    if (params?.actor_id) qs.set("actor_id", params.actor_id);
    if (params?.cursor) qs.set("cursor", params.cursor);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiRequest<ActivityListResponse>(`/activity${suffix}`);
  },
  adminDevice() {
    return apiRequest<AdminDeviceResponse>("/admin/device");
  },
  adminBackups(cursor?: string) {
    const qs = new URLSearchParams();
    if (cursor) qs.set("cursor", cursor);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiRequest<AdminBackupsResponse>(`/admin/backups${suffix}`);
  },
  adminJobs(status?: string, cursor?: string) {
    const qs = new URLSearchParams();
    if (status) qs.set("status", status);
    if (cursor) qs.set("cursor", cursor);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiRequest<AdminJobsResponse>(`/admin/jobs${suffix}`);
  },
  adminLogs(source: "api" | "caddy" | "audit", lines = 120) {
    const qs = new URLSearchParams({ source, lines: String(lines) });
    return apiRequest<AdminLogsResponse>(`/admin/logs?${qs.toString()}`);
  },
  adminCheckStore() {
    return apiRequest<StoreCheckResponse>("/admin/check-store", { method: "POST", csrf: true });
  },

  fileContentUrl(id: string): string {
    return `${API_BASE_URL}/files/${encodeURIComponent(id)}/content`;
  },
  filePreviewUrl(id: string): string {
    return `${API_BASE_URL}/files/${encodeURIComponent(id)}/preview`;
  },
  fileThumbUrl(id: string, width = 400): string {
    return `${API_BASE_URL}/files/${encodeURIComponent(id)}/thumb?w=${width}`;
  },
};
