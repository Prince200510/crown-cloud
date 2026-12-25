import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Activity, HardDrive, Server } from "lucide-react";
import { ApiError, api } from "../../api/client";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime } from "../../app/format";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";

export function DashboardPage() {
  const { user } = useAuth();
  const query = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.dashboard(),
  });

  if (query.isPending) return <LoadingState label="Loading dashboard..." />;
  if (query.isError) {
    const msg = query.error instanceof ApiError ? query.error.detail : "Failed to load dashboard.";
    return <ErrorBanner message={msg} onRetry={() => void query.refetch()} />;
  }

  const { storage, recent_files, recent_activity } = query.data;
  const physical = storage.physical;
  const usedPct = physical
    ? Math.min(100, Math.round(physical.used_percent))
    : storage.quota_bytes && storage.quota_bytes > 0
      ? Math.min(100, Math.round((storage.logical_used_bytes / storage.quota_bytes) * 100))
      : null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">Dashboard</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            Overview of storage capacity, recent files, and activity.
          </p>
        </div>
        {user?.role === "admin" && (
          <Link to="/settings#monitoring" className="cc-btn-secondary">
            <Server className="h-4 w-4" aria-hidden="true" />
            <span>Server Monitoring</span>
          </Link>
        )}
      </div>

      {/* Single Storage Summary Card (no repeated widget grids) */}
      <section aria-labelledby="storage-summary-heading" className="cc-surface rounded-lg p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-center gap-2">
            <HardDrive className="h-5 w-5 text-blue-600" aria-hidden="true" />
            <h2 id="storage-summary-heading" className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Storage Summary
            </h2>
          </div>
          {storage.pending_reserved_bytes > 0 && (
            <span className="rounded bg-blue-50 px-2 py-0.5 text-xs font-medium text-blue-700 dark:bg-blue-950/60 dark:text-blue-300">
              Pending uploads: {formatBytes(storage.pending_reserved_bytes)}
            </span>
          )}
        </div>

        <dl className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-3">
          {physical ? (
            <>
              <div>
                <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">Physical Volume Used</dt>
                <dd className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">
                  {formatBytes(physical.used_bytes)} / {formatBytes(physical.total_bytes)} ({physical.used_percent}%)
                </dd>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Free: {formatBytes(physical.free_bytes)} · Reserve floor: {formatBytes(physical.min_free_reserve_bytes)}
                </p>
              </div>
              <div>
                <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">CrownCloud Logical Stored</dt>
                <dd className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">
                  {formatBytes(storage.logical_used_bytes)}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">Active Items</dt>
                <dd className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">
                  {storage.accessible_file_count ?? 0} files · {storage.accessible_folder_count ?? 0} folders
                </dd>
              </div>
            </>
          ) : (
            <>
              <div>
                <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">Scoped Logical Usage</dt>
                <dd className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">
                  {formatBytes(storage.logical_used_bytes)}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">Account Quota</dt>
                <dd className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">
                  {storage.quota_bytes !== null ? formatBytes(storage.quota_bytes) : "No explicit quota"}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium text-slate-500 dark:text-slate-400">Permitted Scope</dt>
                <dd className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">
                  {storage.accessible_file_count !== null
                    ? `${storage.accessible_file_count} files · ${storage.accessible_folder_count ?? 0} folders`
                    : "Write-only dropbox access"}
                </dd>
              </div>
            </>
          )}
        </dl>

        {usedPct !== null && (
          <div className="mt-4 h-2 w-full overflow-hidden rounded bg-slate-200 dark:bg-slate-800">
            <div
              role="progressbar"
              aria-label="Storage usage percentage"
              aria-valuenow={usedPct}
              aria-valuemin={0}
              aria-valuemax={100}
              className="h-full bg-blue-600"
              style={{ width: `${usedPct}%` }}
            />
          </div>
        )}
      </section>

      {/* Recent Files Table */}
      <section aria-labelledby="recent-files-heading" className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 id="recent-files-heading" className="text-base font-semibold text-slate-900 dark:text-slate-100">
            Recent Files
          </h2>
          {user?.capability_mask !== "W" && (
            <Link to="/recent" className="text-xs font-medium text-blue-600 hover:underline dark:text-blue-400">
              View all
            </Link>
          )}
        </div>
        {recent_files.length === 0 ? (
          <EmptyState
            title="No recent files"
            description={
              user?.capability_mask === "W"
                ? "Write-only accounts cannot browse existing files. Open My Files or Shared Folders to upload."
                : "Uploaded files you have read access to will appear here."
            }
          />
        ) : (
          <div className="cc-surface overflow-x-auto rounded-lg">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Name</th>
                  <th className="px-4 py-2.5 font-medium">Size</th>
                  <th className="px-4 py-2.5 font-medium">Modified</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {recent_files.map((f) => (
                  <tr key={f.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
                    <td className="px-4 py-2.5 font-medium text-slate-900 dark:text-slate-100">{f.name}</td>
                    <td className="px-4 py-2.5 text-slate-600 dark:text-slate-400">{formatBytes(f.byte_count)}</td>
                    <td className="px-4 py-2.5 text-slate-600 dark:text-slate-400">{formatDateTime(f.modified_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Activity Feed */}
      <section aria-labelledby="activity-feed-heading" className="space-y-2">
        <div className="flex items-center gap-2">
          <Activity className="h-4 w-4 text-slate-500" aria-hidden="true" />
          <h2 id="activity-feed-heading" className="text-base font-semibold text-slate-900 dark:text-slate-100">
            Recent Activity
          </h2>
        </div>
        {recent_activity.length === 0 ? (
          <EmptyState title="No recent activity" />
        ) : (
          <div className="cc-surface overflow-x-auto rounded-lg">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Action</th>
                  <th className="px-4 py-2.5 font-medium">Result</th>
                  <th className="px-4 py-2.5 font-medium">Bytes</th>
                  <th className="px-4 py-2.5 font-medium">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {recent_activity.map((ev) => (
                  <tr key={ev.id}>
                    <td className="px-4 py-2 font-mono text-xs text-slate-900 dark:text-slate-100">{ev.action}</td>
                    <td className="px-4 py-2 text-xs">
                      <span
                        className={`rounded px-1.5 py-0.5 font-medium ${
                          ev.result === "success"
                            ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
                            : "bg-red-50 text-red-700 dark:bg-red-950/60 dark:text-red-300"
                        }`}
                      >
                        {ev.result}
                      </span>
                    </td>
                    <td className="px-4 py-2 text-xs text-slate-600 dark:text-slate-400">
                      {ev.bytes !== null ? formatBytes(ev.bytes) : "—"}
                    </td>
                    <td className="px-4 py-2 text-xs text-slate-600 dark:text-slate-400">
                      {formatDateTime(ev.occurred_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
