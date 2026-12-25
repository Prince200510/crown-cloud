import { useQuery } from "@tanstack/react-query";
import { RefreshCw, Server } from "lucide-react";
import { ApiError, api } from "../../api/client";
import { formatBytes, formatDateTime, formatDurationSeconds } from "../../app/format";
import { ErrorBanner, LoadingState } from "../../components/StateViews";

export function ServerMonitoringPanel() {
  const deviceQuery = useQuery({
    queryKey: ["admin-device"],
    queryFn: () => api.adminDevice(),
    refetchInterval: 30_000,
  });
  const backupsQuery = useQuery({
    queryKey: ["admin-backups"],
    queryFn: () => api.adminBackups(),
  });
  const jobsQuery = useQuery({
    queryKey: ["admin-jobs"],
    queryFn: () => api.adminJobs(),
  });

  const refreshAll = () => {
    void deviceQuery.refetch();
    void backupsQuery.refetch();
    void jobsQuery.refetch();
  };

  return (
    <section id="monitoring" aria-labelledby="server-monitoring-heading" className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Server className="h-5 w-5 text-blue-600" aria-hidden="true" />
          <h2 id="server-monitoring-heading" className="text-base font-semibold text-slate-900 dark:text-slate-100">
            Server Monitoring
          </h2>
        </div>
        <button type="button" onClick={refreshAll} className="cc-btn-secondary px-2.5 py-1.5 text-xs">
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      {/* Host Telemetry */}
      {deviceQuery.isPending ? (
        <LoadingState label="Sampling host telemetry..." />
      ) : deviceQuery.isError ? (
        <ErrorBanner
          message={deviceQuery.error instanceof ApiError ? deviceQuery.error.detail : "Unable to load host telemetry."}
          onRetry={() => void deviceQuery.refetch()}
        />
      ) : (
        <div className="cc-surface rounded-lg p-4">
          <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <dt className="text-xs text-slate-500 dark:text-slate-400">Host & OS</dt>
              <dd className="mt-0.5 font-medium text-slate-900 dark:text-slate-100">{deviceQuery.data.hostname}</dd>
              <dd className="text-xs text-slate-600 dark:text-slate-400">{deviceQuery.data.os_version}</dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500 dark:text-slate-400">CPU & Memory</dt>
              <dd className="mt-0.5 font-medium text-slate-900 dark:text-slate-100">
                CPU {deviceQuery.data.cpu_percent}% · RAM {formatBytes(deviceQuery.data.memory_used_bytes)} /{" "}
                {formatBytes(deviceQuery.data.memory_total_bytes)}
              </dd>
              <dd className="text-xs text-slate-600 dark:text-slate-400">
                Boot: {formatDateTime(deviceQuery.data.boot_time)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500 dark:text-slate-400">Service & Tunnel</dt>
              <dd className="mt-0.5 font-medium text-slate-900 dark:text-slate-100">
                WinSW: {deviceQuery.data.service_status} · Tunnel:{" "}
                {deviceQuery.data.tunnel_ready === null
                  ? "Unconfigured"
                  : deviceQuery.data.tunnel_ready
                    ? "Ready"
                    : "Not ready"}
              </dd>
              <dd className="text-xs text-slate-600 dark:text-slate-400">
                SQLite {deviceQuery.data.sqlite_version} · WAL {formatBytes(deviceQuery.data.wal_size_bytes)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500 dark:text-slate-400">Machine Network Traffic</dt>
              <dd className="mt-0.5 text-xs text-slate-800 dark:text-slate-200">
                Sent {formatBytes(deviceQuery.data.machine_net_bytes_sent)} · Recv{" "}
                {formatBytes(deviceQuery.data.machine_net_bytes_recv)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500 dark:text-slate-400">CrownCloud App Transfers</dt>
              <dd className="mt-0.5 text-xs text-slate-800 dark:text-slate-200">
                Sent {formatBytes(deviceQuery.data.app_bytes_sent)} · Recv{" "}
                {formatBytes(deviceQuery.data.app_bytes_received)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500 dark:text-slate-400">SMART Health</dt>
              <dd className="mt-0.5 text-xs text-slate-800 dark:text-slate-200">
                {deviceQuery.data.smart_status ?? "Unavailable without read-only source"}
              </dd>
            </div>
          </dl>
        </div>
      )}

      {/* Backups Summary */}
      {backupsQuery.data && (
        <div className="cc-surface rounded-lg p-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Verified Backups</h3>
            <span className="text-xs text-slate-600 dark:text-slate-400">
              Last verified:{" "}
              {backupsQuery.data.last_verified_at
                ? `${formatDateTime(backupsQuery.data.last_verified_at)} (${formatDurationSeconds(backupsQuery.data.backup_age_seconds)} ago)`
                : "None recorded"}
            </span>
          </div>
          {backupsQuery.data.items.length === 0 ? (
            <p className="text-xs text-slate-500">No backup runs recorded yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 text-slate-500 dark:border-slate-800">
                  <tr>
                    <th className="py-1.5 pr-3">Snapshot</th>
                    <th className="py-1.5 pr-3">Tier</th>
                    <th className="py-1.5 pr-3">Status</th>
                    <th className="py-1.5 pr-3">Objects / Size</th>
                    <th className="py-1.5">Completed</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {backupsQuery.data.items.slice(0, 8).map((b) => (
                    <tr key={b.run_id}>
                      <td className="py-1.5 pr-3 font-mono">{b.snapshot_id}</td>
                      <td className="py-1.5 pr-3">{b.retention_tier}</td>
                      <td className="py-1.5 pr-3 font-medium">{b.status}</td>
                      <td className="py-1.5 pr-3">
                        {b.object_count ?? 0} · {formatBytes(b.total_bytes)}
                      </td>
                      <td className="py-1.5">{formatDateTime(b.completed_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Background Jobs */}
      {jobsQuery.data && (
        <div className="cc-surface rounded-lg p-4">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">Background Jobs</h3>
            {jobsQuery.data.needs_review_count > 0 && (
              <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                {jobsQuery.data.needs_review_count} needs admin review
              </span>
            )}
          </div>
          {jobsQuery.data.items.length === 0 ? (
            <p className="text-xs text-slate-500">No background jobs recorded.</p>
          ) : (
            <ul className="divide-y divide-slate-200 text-xs dark:divide-slate-800">
              {jobsQuery.data.items.slice(0, 8).map((j) => (
                <li key={j.run_id} className="flex flex-wrap justify-between gap-2 py-1.5">
                  <span className="font-mono">
                    {j.kind} ({j.status})
                  </span>
                  <span className="text-slate-500 dark:text-slate-400">
                    {j.error_code ? `Error: ${j.error_code} · ` : ""}
                    {formatDateTime(j.finished_at ?? j.started_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
