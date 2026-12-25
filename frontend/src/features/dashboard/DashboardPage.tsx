import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  Cpu,
  Download,
  File as FileIcon,
  FileImage,
  FileText,
  FileVideo,
  Folder,
  FolderOpen,
  HardDrive,
  Network,
  Server,
  Settings,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { ApiError, api } from "../../api/client";
import { streamDownloadFile } from "../../api/transfers";
import type { NodeSummary } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime, formatDurationSeconds } from "../../app/format";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";
import { RingGauge } from "../../components/TelemetryCharts";
import { PreviewModal } from "../files/PreviewModal";

function getGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function pickFileIcon(mime: string | null) {
  const m = (mime ?? "").toLowerCase();
  if (m.startsWith("image/")) return { Icon: FileImage, cls: "text-emerald-600 dark:text-emerald-400" };
  if (m.startsWith("video/")) return { Icon: FileVideo, cls: "text-blue-600 dark:text-blue-400" };
  if (m === "application/pdf" || m.startsWith("text/")) return { Icon: FileText, cls: "text-rose-600 dark:text-rose-400" };
  return { Icon: FileIcon, cls: "text-slate-500 dark:text-slate-400" };
}

export function DashboardPage() {
  const { user } = useAuth();
  const [previewTarget, setPreviewTarget] = useState<NodeSummary | null>(null);
  const isAdmin = user?.role === "admin";

  const query = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.dashboard(),
    refetchInterval: 30_000,
  });

  const deviceQuery = useQuery({
    queryKey: ["admin-device"],
    queryFn: () => api.adminDevice(),
    enabled: isAdmin,
    refetchInterval: 10_000,
  });

  const rootsQuery = useQuery({
    queryKey: ["roots"],
    queryFn: () => api.listRoots(),
  });

  const primaryRootId = rootsQuery.data?.personal?.[0]?.id ?? null;

  const topFoldersQuery = useQuery({
    queryKey: ["dashboard-top-folders", primaryRootId],
    queryFn: () => api.listNodes({ parent: primaryRootId ?? undefined, sort: "name_asc", limit: 12 }),
    enabled: Boolean(primaryRootId) && user?.capability_mask !== "W",
  });

  if (query.isPending) return <LoadingState label="Loading workspace overview..." />;
  if (query.isError) {
    const msg = query.error instanceof ApiError ? query.error.detail : "Failed to load dashboard.";
    return <ErrorBanner message={msg} onRetry={() => void query.refetch()} />;
  }

  const { storage, recent_files, recent_activity, active_uploads } = query.data;
  const physical = storage.physical;
  const device = deviceQuery.data;
  const usedPct = physical
    ? Math.min(100, Math.round(physical.used_percent))
    : storage.quota_bytes && storage.quota_bytes > 0
      ? Math.min(100, Math.round((storage.logical_used_bytes / storage.quota_bytes) * 100))
      : 0;

  const servicesList = device?.services ?? [];
  const runningServices = servicesList.filter((s) => s.status === "running").length;
  const memPct =
    device && device.memory_total_bytes > 0
      ? Math.round(device.memory_percent ?? (device.memory_used_bytes / device.memory_total_bytes) * 100)
      : 0;
  const topFolders = (topFoldersQuery.data?.items ?? []).filter((n) => n.kind === "folder").slice(0, 8);
  const highDiskVolumes = (device?.volumes ?? []).filter((v) => v.used_percent >= 85);

  return (
    <div className="space-y-6">
      {highDiskVolumes.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-800 dark:border-rose-400/30 dark:bg-rose-500/15 dark:text-rose-200"
        >
          <div className="flex items-center gap-2.5">
            <AlertTriangle className="h-4 w-4 shrink-0 text-rose-600 dark:text-rose-400" />
            <span className="font-semibold">
              Disk Space Warning:{" "}
              {highDiskVolumes
                .map((v) => `${v.mountpoint} is ${Math.round(v.used_percent)}% full (${formatBytes(v.free_bytes)} free)`)
                .join(" · ")}
            </span>
          </div>
          <Link to="/settings#monitoring" className="font-semibold underline hover:opacity-80">
            Inspect Server Monitor
          </Link>
        </div>
      )}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center rounded-full bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-blue-700 uppercase dark:bg-blue-500/15 dark:text-blue-300">
              {getGreeting()}
            </span>
            {device && (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                <CheckCircle2 className="h-3 w-3" />
                <span>{device.hostname} · Up {formatDurationSeconds(device.uptime_seconds ?? 0)}</span>
              </span>
            )}
          </div>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
            Mission Control
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Live drive storage, host compute health, quick folders, and real-time activity.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <Link to="/files" className="cc-btn-primary">
            <FolderOpen className="h-4 w-4" aria-hidden="true" />
            <span>Open My Drive</span>
          </Link>
          {isAdmin && (
            <Link to="/settings#monitoring" className="cc-btn-secondary">
              <Server className="h-4 w-4 text-blue-600 dark:text-blue-400" aria-hidden="true" />
              <span>Full Server Monitor</span>
            </Link>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="cc-surface flex items-center justify-between gap-4 rounded-2xl p-5">
          <div className="min-w-0">
            <p className="text-[11px] font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
              Drive Storage
            </p>
            <p className="mt-1.5 text-xl font-bold tracking-tight text-slate-900 dark:text-white">
              {physical ? formatBytes(physical.free_bytes) : formatBytes(storage.logical_used_bytes)}
            </p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              {physical ? `free of ${formatBytes(physical.total_bytes)}` : "logical usage"}
            </p>
          </div>
          <RingGauge percent={usedPct} size={72} strokeWidth={7} label={`${usedPct}%`} />
        </div>

        <Link
          to={isAdmin ? "/settings#monitoring" : "/files"}
          className="cc-surface group flex flex-col justify-between rounded-2xl p-5 transition-all hover:border-blue-400/70 dark:hover:border-blue-400/50"
        >
          <div className="flex items-center justify-between">
            <p className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
              <Cpu className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" />
              <span>{isAdmin ? "Host Compute" : "Workspace Status"}</span>
            </p>
            <ArrowUpRight className="h-4 w-4 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-blue-600" />
          </div>
          {isAdmin && device ? (
            <div className="mt-3 space-y-2">
              <div>
                <div className="flex justify-between text-xs">
                  <span className="text-slate-600 dark:text-slate-300">CPU</span>
                  <span className="font-mono font-semibold text-slate-900 dark:text-white">
                    {Math.round(device.cpu_percent)}%
                  </span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
                  <div className="h-full rounded-full bg-blue-600 transition-all duration-300 dark:bg-blue-500" style={{ width: `${Math.min(100, Math.round(device.cpu_percent))}%` }} />
                </div>
              </div>
              <div>
                <div className="flex justify-between text-xs">
                  <span className="text-slate-600 dark:text-slate-300">RAM</span>
                  <span className="font-mono font-semibold text-slate-900 dark:text-white">{memPct}%</span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
                  <div className="h-full rounded-full bg-sky-500 transition-all duration-300" style={{ width: `${memPct}%` }} />
                </div>
              </div>
            </div>
          ) : (
            <p className="mt-3 text-lg font-bold text-slate-900 dark:text-white">Online & Ready</p>
          )}
        </Link>

        <div className="cc-surface flex flex-col justify-between rounded-2xl p-5">
          <p className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
            <Network className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
            <span>Transfers & Traffic</span>
          </p>
          <div className="mt-2.5">
            <p className="text-lg font-bold tracking-tight text-slate-900 dark:text-white">
              {device ? `↑ ${formatBytes(device.app_bytes_sent)} · ↓ ${formatBytes(device.app_bytes_received)}` : `${active_uploads.length} active`}
            </p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              {active_uploads.length > 0
                ? `${active_uploads.length} upload(s) in flight`
                : device
                  ? `${device.active_connections ?? 0} live TCP connections`
                  : "No active uploads"}
            </p>
          </div>
        </div>

        <div className="cc-surface flex flex-col justify-between rounded-2xl p-5">
          <p className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
            <span>System Health</span>
          </p>
          <div className="mt-2.5">
            <p className="text-lg font-bold text-emerald-600 dark:text-emerald-400">
              {servicesList.length > 0
                ? `${runningServices}/${servicesList.length} Services Running`
                : "All Systems Healthy"}
            </p>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              {user?.totp_enabled ? "HTTPS + 2FA enabled" : "HTTPS protected · 2FA optional"}
            </p>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <section aria-labelledby="storage-summary-heading" className="cc-surface rounded-2xl p-6 lg:col-span-2">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm">
                <HardDrive className="h-5 w-5" aria-hidden="true" />
              </div>
              <div>
                <h2 id="storage-summary-heading" className="text-base font-semibold text-slate-900 dark:text-white">
                  Storage & Mounted Volumes
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Live local NTFS drive space and reserve protection
                </p>
              </div>
            </div>
            {storage.pending_reserved_bytes > 0 && (
              <span className="rounded-full bg-blue-50 px-3 py-1 text-xs font-semibold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300">
                Pending: {formatBytes(storage.pending_reserved_bytes)}
              </span>
            )}
          </div>

          {device && device.volumes && device.volumes.length > 0 ? (
            <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2">
              {device.volumes.map((vol) => {
                const pct = Math.min(100, Math.round(vol.used_percent));
                const barCls =
                  pct >= 85 ? "bg-rose-500" : pct >= 70 ? "bg-amber-500" : "bg-blue-600 dark:bg-blue-500";
                return (
                  <div key={vol.mountpoint} className="cc-surface-subtle rounded-xl p-4">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-sm font-bold text-slate-900 dark:text-white">
                        Drive {vol.mountpoint}
                      </span>
                      <span className="rounded-md bg-slate-200/80 px-2 py-0.5 font-mono text-[10px] font-semibold text-slate-600 dark:bg-white/10 dark:text-slate-300">
                        {vol.fstype}
                      </span>
                    </div>
                    <p className="mt-2 text-base font-bold text-slate-900 dark:text-white">
                      {formatBytes(vol.used_bytes)}{" "}
                      <span className="text-xs font-normal text-slate-500 dark:text-slate-400">
                        / {formatBytes(vol.total_bytes)}
                      </span>
                    </p>
                    <div className="mt-2.5 h-2 overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
                      <div className={`h-full rounded-full ${barCls}`} style={{ width: `${pct}%` }} />
                    </div>
                    <div className="mt-1.5 flex justify-between text-[11px] text-slate-500 dark:text-slate-400">
                      <span>Free: {formatBytes(vol.free_bytes)}</span>
                      <span className="font-semibold text-slate-700 dark:text-slate-200">{pct}% used</span>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="mt-5 space-y-3">
              <div className="flex justify-between text-xs text-slate-600 dark:text-slate-300">
                <span>Used: {formatBytes(physical ? physical.used_bytes : storage.logical_used_bytes)}</span>
                <span>{usedPct}%</span>
              </div>
              <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
                <div
                  role="progressbar"
                  aria-label="Storage usage percentage"
                  aria-valuenow={usedPct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  className="h-full rounded-full bg-blue-600 dark:bg-blue-500"
                  style={{ width: `${usedPct}%` }}
                />
              </div>
            </div>
          )}

          {topFolders.length > 0 && (
            <div className="mt-5 border-t border-slate-200/75 pt-4 dark:border-white/[0.07]">
              <div className="mb-2.5 flex items-center justify-between">
                <h3 className="text-xs font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">
                  Drive Folders
                </h3>
                <Link to="/files" className="text-xs font-semibold text-blue-600 hover:underline dark:text-blue-400">
                  Browse all
                </Link>
              </div>
              <div className="flex flex-wrap gap-2">
                {topFolders.map((folder) => (
                  <Link
                    key={folder.id}
                    to={`/files?folder=${encodeURIComponent(folder.id)}`}
                    className="cc-surface-subtle inline-flex cursor-pointer items-center gap-2 rounded-xl px-3 py-1.5 text-xs font-medium text-slate-800 transition-colors hover:border-blue-400/70 hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:border-blue-400/40 dark:hover:bg-blue-500/15 dark:hover:text-blue-300"
                  >
                    <Folder className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" />
                    <span className="max-w-[10rem] truncate">{folder.name}</span>
                  </Link>
                ))}
              </div>
            </div>
          )}
        </section>

        <section className="cc-surface flex flex-col justify-between rounded-2xl p-6">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">Quick Workspace</h2>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Jump straight to files, recovery, or controls.
            </p>
            <div className="mt-4 space-y-2">
              <Link
                to="/files"
                className="cc-surface-subtle group flex cursor-pointer items-center justify-between rounded-xl px-3.5 py-3 transition-all hover:border-blue-400/70 hover:bg-blue-50/50 dark:hover:border-blue-400/40 dark:hover:bg-blue-500/10"
              >
                <span className="flex items-center gap-3 text-sm font-medium text-slate-800 dark:text-slate-100">
                  <FolderOpen className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                  <span>Browse My Drive</span>
                </span>
                <ArrowUpRight className="h-4 w-4 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-blue-600" />
              </Link>
              <Link
                to="/recent"
                className="cc-surface-subtle group flex cursor-pointer items-center justify-between rounded-xl px-3.5 py-3 transition-all hover:border-blue-400/70 hover:bg-blue-50/50 dark:hover:border-blue-400/40 dark:hover:bg-blue-500/10"
              >
                <span className="flex items-center gap-3 text-sm font-medium text-slate-800 dark:text-slate-100">
                  <Clock className="h-4 w-4 text-sky-600 dark:text-sky-400" />
                  <span>Recent Files</span>
                </span>
                <ArrowUpRight className="h-4 w-4 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-sky-600" />
              </Link>
              <Link
                to="/trash"
                className="cc-surface-subtle group flex cursor-pointer items-center justify-between rounded-xl px-3.5 py-3 transition-all hover:border-rose-400/60 hover:bg-rose-50/40 dark:hover:border-rose-400/40 dark:hover:bg-rose-500/10"
              >
                <span className="flex items-center gap-3 text-sm font-medium text-slate-800 dark:text-slate-100">
                  <Trash2 className="h-4 w-4 text-rose-500" />
                  <span>Trash & Recovery</span>
                </span>
                <ArrowUpRight className="h-4 w-4 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-rose-500" />
              </Link>
              <Link
                to="/settings"
                className="cc-surface-subtle group flex cursor-pointer items-center justify-between rounded-xl px-3.5 py-3 transition-all hover:border-blue-400/70 hover:bg-blue-50/50 dark:hover:border-blue-400/40 dark:hover:bg-blue-500/10"
              >
                <span className="flex items-center gap-3 text-sm font-medium text-slate-800 dark:text-slate-100">
                  <Settings className="h-4 w-4 text-slate-500 dark:text-slate-400" />
                  <span>Settings & Security</span>
                </span>
                <ArrowUpRight className="h-4 w-4 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-blue-600" />
              </Link>
            </div>
          </div>

          <div className="mt-5 flex items-center gap-2.5 rounded-xl bg-emerald-500/12 px-3.5 py-2.5 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
            <ShieldCheck className="h-4 w-4 shrink-0" />
            <span>{physical ? `Reserve floor: ${formatBytes(physical.min_free_reserve_bytes)}` : "Session protected"}</span>
          </div>
        </section>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <section aria-labelledby="recent-files-heading" className="cc-surface overflow-hidden rounded-2xl">
          <div className="flex items-center justify-between border-b border-slate-200/75 px-5 py-4 dark:border-white/[0.07]">
            <div className="flex items-center gap-2.5">
              <Clock className="h-4 w-4 text-blue-600 dark:text-blue-400" aria-hidden="true" />
              <h2 id="recent-files-heading" className="text-sm font-semibold text-slate-900 dark:text-white">
                Recent Files
              </h2>
            </div>
            {user?.capability_mask !== "W" && (
              <Link
                to="/recent"
                className="text-xs font-semibold text-blue-600 transition-colors hover:text-blue-500 dark:text-blue-400"
              >
                View all
              </Link>
            )}
          </div>
          {recent_files.length === 0 ? (
            <div className="p-5">
              <EmptyState
                title="No recent files"
                description={
                  user?.capability_mask === "W"
                    ? "Write-only accounts cannot browse existing files. Open My Files or Shared Folders to upload."
                    : "Files modified or uploaded on your drive will appear here."
                }
              />
            </div>
          ) : (
            <ul className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
              {recent_files.map((f) => {
                const { Icon, cls } = pickFileIcon(f.detected_mime);
                return (
                  <li
                    key={f.id}
                    onClick={() => setPreviewTarget(f)}
                    className="group flex cursor-pointer items-center justify-between gap-3 px-5 py-3 text-sm transition-colors hover:bg-blue-50/50 dark:hover:bg-white/[0.04]"
                  >
                    <div className="flex min-w-0 items-center gap-3">
                      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-100 dark:bg-white/[0.06]">
                        <Icon className={`h-4 w-4 ${cls}`} aria-hidden="true" />
                      </div>
                      <div className="min-w-0">
                        <p className="truncate font-medium text-slate-900 dark:text-slate-100">{f.name}</p>
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          {formatBytes(f.byte_count)} · {formatDateTime(f.modified_at)}
                        </p>
                      </div>
                    </div>
                    <button
                      type="button"
                      aria-label={`Download ${f.name}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        void streamDownloadFile(f.id, f.name);
                      }}
                      className="shrink-0 cursor-pointer rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-emerald-50 hover:text-emerald-600 dark:hover:bg-emerald-500/15 dark:hover:text-emerald-300"
                    >
                      <Download className="h-4 w-4" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section aria-labelledby="activity-feed-heading" className="cc-surface overflow-hidden rounded-2xl">
          <div className="flex items-center gap-2.5 border-b border-slate-200/75 px-5 py-4 dark:border-white/[0.07]">
            <Activity className="h-4 w-4 text-blue-600 dark:text-blue-400" aria-hidden="true" />
            <h2 id="activity-feed-heading" className="text-sm font-semibold text-slate-900 dark:text-white">
              Recent Activity
            </h2>
          </div>
          {recent_activity.length === 0 ? (
            <div className="p-5">
              <EmptyState title="No recent activity" />
            </div>
          ) : (
            <ul className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
              {recent_activity.map((ev) => (
                <li key={ev.id} className="flex items-center justify-between gap-3 px-5 py-3 text-xs">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate font-mono font-semibold text-slate-900 dark:text-slate-100">
                        {ev.action}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${
                          ev.result === "success"
                            ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                            : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                        }`}
                      >
                        {ev.result}
                      </span>
                    </div>
                    <p className="mt-0.5 text-slate-500 dark:text-slate-400">
                      {formatDateTime(ev.occurred_at)}
                    </p>
                  </div>
                  {ev.bytes !== null && (
                    <span className="shrink-0 rounded-lg bg-slate-100 px-2 py-1 font-mono text-[11px] font-medium text-slate-600 dark:bg-white/[0.06] dark:text-slate-300">
                      {formatBytes(ev.bytes)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <PreviewModal node={previewTarget} onClose={() => setPreviewTarget(null)} />
    </div>
  );
}
