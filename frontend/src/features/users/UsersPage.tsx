import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Shield, UserPlus, UserX } from "lucide-react";
import { ApiError, api } from "../../api/client";
import type { AdminUserRecord, CapabilityMask, GrantInput, UserRole } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime } from "../../app/format";
import { ModalDialog } from "../../components/ModalDialog";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";

export function UsersPage() {
  const { user, requestFreshAuth } = useAuth();
  const queryClient = useQueryClient();

  const [error, setError] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [newTempPw, setNewTempPw] = useState("");
  const [newRole, setNewRole] = useState<UserRole>("user");
  const [newMask, setNewMask] = useState<"R" | "W" | "RW">("RW");
  const [newQuotaGb, setNewQuotaGb] = useState("");

  const [selectedUser, setSelectedUser] = useState<AdminUserRecord | null>(null);
  const [grantRows, setGrantRows] = useState<GrantInput[]>([]);
  const [grantsOpen, setGrantsOpen] = useState(false);

  const [resetTarget, setResetTarget] = useState<AdminUserRecord | null>(null);
  const [resetPw, setResetPw] = useState("");

  const isAdmin = user?.role === "admin";
  const usersQuery = useQuery({
    queryKey: ["admin-users"],
    queryFn: () => api.listUsers(true),
    enabled: isAdmin,
  });

  const rootsQuery = useQuery({
    queryKey: ["roots"],
    queryFn: () => api.listRoots(),
    enabled: isAdmin,
  });

  const sessionsQuery = useQuery({
    queryKey: ["user-sessions", selectedUser?.id],
    queryFn: () => api.listUserSessions(selectedUser!.id),
    enabled: isAdmin && Boolean(selectedUser),
  });

  const withReauthRetry = async <T,>(fn: () => Promise<T>): Promise<T | null> => {
    setError(null);
    try {
      return await fn();
    } catch (err) {
      if (err instanceof ApiError && err.status === 403 && err.code === "reauth_required") {
        const ok = await requestFreshAuth();
        if (!ok) return null;
        try {
          return await fn();
        } catch (retryErr) {
          setError(retryErr instanceof ApiError ? retryErr.detail : "Action failed.");
          return null;
        }
      }
      setError(err instanceof ApiError ? err.detail : "Action failed.");
      return null;
    }
  };

  if (!isAdmin) {
    return <EmptyState title="Administrator access required" description="This section is restricted to administrators." />;
  }

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    const quotaBytes = newQuotaGb.trim() ? Math.round(Number(newQuotaGb) * 1024 * 1024 * 1024) : null;
    const res = await withReauthRetry(() =>
      api.createUser({
        email: newEmail.trim(),
        temporary_password: newTempPw,
        role: newRole,
        capability_mask: newRole === "admin" ? "RW" : newMask,
        quota_bytes: quotaBytes,
      }),
    );
    if (res) {
      setCreateOpen(false);
      setNewEmail("");
      setNewTempPw("");
      setNewQuotaGb("");
      void queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    }
  };

  const openGrantsEditor = async (target: AdminUserRecord) => {
    setError(null);
    setSelectedUser(target);
    try {
      const resp = await api.getUserGrants(target.id);
      setGrantRows(
        resp.grants.map((g) => ({
          folder_id: g.folder_id,
          mask: g.explicit_mask,
          entry_type: g.entry_type,
        })),
      );
      setGrantsOpen(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load grants.");
    }
  };

  const handleSaveGrants = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedUser) return;
    const res = await withReauthRetry(() => api.putUserGrants(selectedUser.id, { grants: grantRows }));
    if (res) {
      setGrantsOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    }
  };

  const handleToggleActive = async (target: AdminUserRecord) => {
    const res = await withReauthRetry(() => api.updateUser(target.id, { active: !target.active }));
    if (res) void queryClient.invalidateQueries({ queryKey: ["admin-users"] });
  };

  const handleRetireUser = async (target: AdminUserRecord) => {
    const res = await withReauthRetry(() => api.deleteUser(target.id));
    if (res !== null) void queryClient.invalidateQueries({ queryKey: ["admin-users"] });
  };

  const handleResetPassword = async (e: FormEvent) => {
    e.preventDefault();
    if (!resetTarget) return;
    const res = await withReauthRetry(() =>
      api.resetUserPassword(resetTarget.id, { temporary_password: resetPw }),
    );
    if (res !== null) {
      setResetTarget(null);
      setResetPw("");
      void queryClient.invalidateQueries({ queryKey: ["admin-users"] });
    }
  };

  const handleRevokeSessions = async (target: AdminUserRecord) => {
    const res = await withReauthRetry(() => api.revokeUserSessions(target.id));
    if (res !== null) void queryClient.invalidateQueries({ queryKey: ["user-sessions", target.id] });
  };

  const availableFolders = rootsQuery.data?.personal ?? [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
            User Management
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Manage accounts, capability masks, folder grants, and active sessions.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setError(null);
            setCreateOpen(true);
          }}
          className="cc-btn-primary"
        >
          <UserPlus className="h-4 w-4" aria-hidden="true" />
          <span>New User</span>
        </button>
      </div>

      {error && <ErrorBanner message={error} />}

      {usersQuery.isPending ? (
        <LoadingState label="Loading accounts..." />
      ) : usersQuery.isError ? (
        <ErrorBanner
          message={usersQuery.error instanceof ApiError ? usersQuery.error.detail : "Failed to load users."}
          onRetry={() => void usersQuery.refetch()}
        />
      ) : (
        <div className="cc-surface overflow-hidden rounded-2xl">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200/80 bg-slate-50/70 text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:border-white/[0.07] dark:bg-slate-950/50 dark:text-slate-400">
                <tr>
                  <th className="px-5 py-3">Account</th>
                  <th className="px-5 py-3">Role / Mask</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3">Quota</th>
                  <th className="px-5 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
                {usersQuery.data.items.map((u) => {
                  const retired = Boolean(u.deleted_at);
                  const initials = u.email.slice(0, 2).toUpperCase();
                  return (
                    <tr key={u.id} className="transition-colors hover:bg-slate-50/70 dark:hover:bg-white/[0.03]">
                      <td className="px-5 py-3.5">
                        <div className="flex items-center gap-3">
                          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-xs font-bold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300">
                            {initials}
                          </div>
                          <div>
                            <p className="font-semibold text-slate-900 dark:text-white">{u.email}</p>
                            <p className="text-xs text-slate-500 dark:text-slate-400">
                              {u.totp_enabled ? "TOTP active" : "No TOTP"} · Created {formatDateTime(u.created_at)}
                            </p>
                          </div>
                        </div>
                      </td>
                      <td className="px-5 py-3.5 font-mono text-xs text-slate-700 dark:text-slate-300">
                        <span className="rounded-lg bg-slate-100 px-2 py-1 dark:bg-white/[0.06]">
                          {u.role} / {u.capability_mask}
                        </span>
                      </td>
                      <td className="px-5 py-3.5 text-xs">
                        {retired ? (
                          <span className="rounded-full bg-slate-200 px-2.5 py-0.5 font-semibold text-slate-700 dark:bg-white/10 dark:text-slate-300">
                            Retired
                          </span>
                        ) : u.active ? (
                          <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 font-semibold text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
                            Active
                          </span>
                        ) : (
                          <span className="rounded-full bg-amber-50 px-2.5 py-0.5 font-semibold text-amber-800 dark:bg-amber-500/15 dark:text-amber-300">
                            Disabled
                          </span>
                        )}
                      </td>
                      <td className="px-5 py-3.5 text-xs text-slate-500 dark:text-slate-400">
                        {u.quota_bytes !== null ? formatBytes(u.quota_bytes) : "Unlimited"}
                      </td>
                      <td className="px-5 py-3.5">
                        {!retired && (
                          <div className="flex flex-wrap justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => void openGrantsEditor(u)}
                              className="cc-btn-secondary px-2.5 py-1.5 text-xs"
                            >
                              <Shield className="h-3.5 w-3.5 text-indigo-500" aria-hidden="true" />
                              <span>Grants</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setResetTarget(u);
                                setResetPw("");
                              }}
                              className="cc-btn-secondary px-2.5 py-1.5 text-xs"
                            >
                              <KeyRound className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" aria-hidden="true" />
                              <span>Reset PW</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleToggleActive(u)}
                              className="cc-btn-secondary px-2.5 py-1.5 text-xs"
                            >
                              {u.active ? "Disable" : "Enable"}
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleRevokeSessions(u)}
                              className="cc-btn-secondary px-2.5 py-1.5 text-xs"
                            >
                              Revoke
                            </button>
                            <button
                              type="button"
                              onClick={() => void handleRetireUser(u)}
                              className="cc-btn-danger px-2.5 py-1.5 text-xs"
                            >
                              <UserX className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>Retire</span>
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {selectedUser && sessionsQuery.data && (
        <section className="cc-surface rounded-2xl p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
              Active sessions for {selectedUser.email} ({sessionsQuery.data.items.length})
            </h2>
            <button
              type="button"
              onClick={() => void handleRevokeSessions(selectedUser)}
              className="cc-btn-secondary px-3 py-1.5 text-xs"
            >
              Revoke all
            </button>
          </div>
          {sessionsQuery.data.items.length === 0 ? (
            <p className="mt-2 text-xs text-slate-500">No active sessions.</p>
          ) : (
            <ul className="mt-3 divide-y divide-slate-200/70 text-xs dark:divide-white/[0.06]">
              {sessionsQuery.data.items.map((s) => (
                <li key={s.id} className="flex flex-wrap justify-between gap-2 py-2.5">
                  <span className="font-mono text-slate-800 dark:text-slate-200">{s.id}</span>
                  <span className="text-slate-500 dark:text-slate-400">
                    IP: {s.created_ip ?? "—"} · Last active: {formatDateTime(s.last_interaction_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      <ModalDialog open={createOpen} title="Create user account" onClose={() => setCreateOpen(false)}>
        <form onSubmit={handleCreateUser} className="space-y-4">
          <div>
            <label htmlFor="cu-email" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Email
            </label>
            <input
              id="cu-email"
              type="email"
              required
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              className="cc-input"
            />
          </div>
          <div>
            <label htmlFor="cu-pw" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Temporary passphrase (must change on first sign-in)
            </label>
            <input
              id="cu-pw"
              type="password"
              required
              minLength={12}
              value={newTempPw}
              onChange={(e) => setNewTempPw(e.target.value)}
              className="cc-input"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="cu-role" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
                Role
              </label>
              <select
                id="cu-role"
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as UserRole)}
                className="cc-input"
              >
                <option value="user">Regular User</option>
                <option value="admin">Administrator</option>
              </select>
            </div>
            <div>
              <label htmlFor="cu-mask" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
                Max capability
              </label>
              <select
                id="cu-mask"
                value={newRole === "admin" ? "RW" : newMask}
                disabled={newRole === "admin"}
                onChange={(e) => setNewMask(e.target.value as "R" | "W" | "RW")}
                className="cc-input"
              >
                <option value="R">R (Read only)</option>
                <option value="W">W (Blind upload only)</option>
                <option value="RW">RW (Read & Write)</option>
              </select>
            </div>
          </div>
          <div>
            <label htmlFor="cu-quota" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Optional quota (GiB)
            </label>
            <input
              id="cu-quota"
              type="number"
              min="0"
              step="0.5"
              value={newQuotaGb}
              onChange={(e) => setNewQuotaGb(e.target.value)}
              className="cc-input"
              placeholder="Leave blank for unlimited"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={() => setCreateOpen(false)} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" className="cc-btn-primary">
              Create account
            </button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={grantsOpen}
        title={`Folder grants: ${selectedUser?.email ?? ""}`}
        description={`Account max capability: ${selectedUser?.capability_mask ?? ""}. Effective access is capability intersected with nearest grant.`}
        onClose={() => setGrantsOpen(false)}
        maxWidthClass="max-w-xl"
      >
        <form onSubmit={handleSaveGrants} className="space-y-3">
          {grantRows.map((row, idx) => (
            <div key={`${row.folder_id}-${idx}`} className="grid grid-cols-1 gap-2 sm:grid-cols-4">
              <select
                aria-label="Grant folder"
                value={row.folder_id}
                onChange={(e) =>
                  setGrantRows((prev) => prev.map((r, i) => (i === idx ? { ...r, folder_id: e.target.value } : r)))
                }
                className="cc-input sm:col-span-2"
              >
                <option value="">Select folder...</option>
                {availableFolders.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name}
                  </option>
                ))}
              </select>
              <select
                aria-label="Grant mask"
                value={row.mask}
                onChange={(e) => {
                  const nextMask = e.target.value as CapabilityMask;
                  setGrantRows((prev) =>
                    prev.map((r, i) =>
                      i === idx
                        ? { ...r, mask: nextMask, entry_type: nextMask === "NONE" ? "override" : r.entry_type }
                        : r,
                    ),
                  );
                }}
                className="cc-input"
              >
                <option value="RW">RW</option>
                <option value="R">R</option>
                <option value="W">W</option>
                <option value="NONE">NONE (Deny)</option>
              </select>
              <div className="flex items-center gap-1">
                <select
                  aria-label="Grant entry type"
                  value={row.mask === "NONE" ? "override" : row.entry_type}
                  disabled={row.mask === "NONE"}
                  onChange={(e) =>
                    setGrantRows((prev) =>
                      prev.map((r, i) =>
                        i === idx ? { ...r, entry_type: e.target.value as GrantInput["entry_type"] } : r,
                      ),
                    )
                  }
                  className="cc-input"
                >
                  <option value="personal">Personal</option>
                  <option value="shared">Shared</option>
                  <option value="override">Override</option>
                </select>
                <button
                  type="button"
                  onClick={() => setGrantRows((prev) => prev.filter((_, i) => i !== idx))}
                  className="cc-btn-secondary px-2.5 py-2 text-xs"
                  aria-label="Remove grant row"
                >
                  ×
                </button>
              </div>
            </div>
          ))}
          <button
            type="button"
            onClick={() =>
              setGrantRows((prev) => [
                ...prev,
                { folder_id: availableFolders[0]?.id ?? "", mask: "R", entry_type: "shared" },
              ])
            }
            className="cc-btn-secondary text-xs"
          >
            + Add folder grant
          </button>
          <div className="flex justify-end gap-2 pt-2">
            <button type="button" onClick={() => setGrantsOpen(false)} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" className="cc-btn-primary">
              Save grants
            </button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={Boolean(resetTarget)}
        title={`Reset password: ${resetTarget?.email ?? ""}`}
        description="Forces password change on next sign-in and revokes all active sessions."
        onClose={() => setResetTarget(null)}
        maxWidthClass="max-w-md"
      >
        <form onSubmit={handleResetPassword} className="space-y-4">
          <div>
            <label htmlFor="rp-temp" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Temporary passphrase
            </label>
            <input
              id="rp-temp"
              type="password"
              required
              minLength={12}
              value={resetPw}
              onChange={(e) => setResetPw(e.target.value)}
              className="cc-input"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setResetTarget(null)} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" className="cc-btn-primary">
              Reset password
            </button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
}
