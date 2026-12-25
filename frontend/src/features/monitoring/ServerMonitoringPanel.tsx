import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  HardDrive,
  MemoryStick,
  Network,
  Pause,
  Play,
  PlugZap,
  RefreshCw,
  Server,
  ShieldCheck,
  Terminal,
  Wifi,
  XCircle,
} from "lucide-react";
import { ApiError, api } from "../../api/client";
import type { AdminDeviceResponse, StoreCheckResponse } from "../../api/types";
import { formatBytes, formatDateTime, formatDurationSeconds } from "../../app/format";
import { ErrorBanner, LoadingState } from "../../components/StateViews";
import {
  CoreHeatmapBars,
  DualSparkline,
  LiveSparkline,
  RingGauge,
} from "../../components/TelemetryCharts";

interface SamplePoint {
  ts: number;
  cpu: number;
  mem: number;
  netSentRate: number;
  netRecvRate: number;
  diskReadRate: number;
  diskWriteRate: number;
}

const MAX_HISTORY = 30;

function formatRate(bytesPerSec: number): string {
  if (!Number.isFinite(bytesPerSec) || bytesPerSec <= 0) return "0 B/s";
  return `${formatBytes(Math.round(bytesPerSec))}/s`;
}

function formatClockGhz(mhz: number | null | undefined): string {
  if (!mhz || mhz <= 0) return "—";
  if (mhz >= 1000) return `${(mhz / 1000).toFixed(2)} GHz`;
  return `${Math.round(mhz)} MHz`;
}

export function ServerMonitoringPanel() {
  const [intervalMs, setIntervalMs] = useState<number>(5000);
  const [paused, setPaused] = useState<boolean>(false);
  const [history, setHistory] = useState<SamplePoint[]>([]);
  const [logSource, setLogSource] = useState<"api" | "caddy" | "audit">("api");
  const [logFilter, setLogFilter] = useState("");
  const [storeCheckResult, setStoreCheckResult] = useState<StoreCheckResponse | null>(null);
  const prevRawRef = useRef<{
    ts: number;
    netSent: number;
    netRecv: number;
    diskRead: number;
    diskWrite: number;
  } | null>(null);

  const deviceQuery = useQuery({
    queryKey: ["admin-device"],
    queryFn: () => api.adminDevice(),
    refetchInterval: paused ? false : intervalMs,
  });
  const backupsQuery = useQuery({
    queryKey: ["admin-backups"],
    queryFn: () => api.adminBackups(),
  });
  const jobsQuery = useQuery({
    queryKey: ["admin-jobs"],
    queryFn: () => api.adminJobs(),
  });
  const logsQuery = useQuery({
    queryKey: ["admin-logs", logSource],
    queryFn: () => api.adminLogs(logSource, 150),
  });
  const storeCheckMut = useMutation({
    mutationFn: () => api.adminCheckStore(),
    onSuccess: (res) => setStoreCheckResult(res),
  });

  useEffect(() => {
    const d: AdminDeviceResponse | undefined = deviceQuery.data;
    if (!d) return;
    const nowMs = Date.parse(d.sampled_at) || Date.now();
    const memPct =
      d.memory_percent ??
      (d.memory_total_bytes > 0 ? Math.round((d.memory_used_bytes / d.memory_total_bytes) * 1000) / 10 : 0);
    const diskR = d.disk_read_bytes ?? 0;
    const diskW = d.disk_write_bytes ?? 0;

    let netSentRate = 0;
    let netRecvRate = 0;
    let diskReadRate = 0;
    let diskWriteRate = 0;

    const prev = prevRawRef.current;
    if (prev && nowMs > prev.ts) {
      const dt = (nowMs - prev.ts) / 1000;
      netSentRate = Math.max(0, (d.machine_net_bytes_sent - prev.netSent) / dt);
      netRecvRate = Math.max(0, (d.machine_net_bytes_recv - prev.netRecv) / dt);
      diskReadRate = Math.max(0, (diskR - prev.diskRead) / dt);
      diskWriteRate = Math.max(0, (diskW - prev.diskWrite) / dt);
    }

    if (!prev || nowMs !== prev.ts) {
      prevRawRef.current = {
        ts: nowMs,
        netSent: d.machine_net_bytes_sent,
        netRecv: d.machine_net_bytes_recv,
        diskRead: diskR,
        diskWrite: diskW,
      };
      setHistory((cur) => [
        ...cur.slice(-(MAX_HISTORY - 1)),
        {
          ts: nowMs,
          cpu: d.cpu_percent,
          mem: memPct,
          netSentRate,
          netRecvRate,
          diskReadRate,
          diskWriteRate,
        },
      ]);
    }
  }, [deviceQuery.data]);

  const refreshAll = () => {
    void deviceQuery.refetch();
    void backupsQuery.refetch();
    void jobsQuery.refetch();
    void logsQuery.refetch();
  };

  const d = deviceQuery.data;
  const highDiskVolumes = (d?.volumes ?? []).filter((v) => v.used_percent >= 85);
  const filteredLogLines = (logsQuery.data?.lines ?? []).filter((ln) =>
    logFilter.trim() ? ln.toLowerCase().includes(logFilter.trim().toLowerCase()) : true,
  );
  const memPct = d
    ? d.memory_percent ??
      (d.memory_total_bytes > 0 ? Math.round((d.memory_used_bytes / d.memory_total_bytes) * 1000) / 10 : 0)
    : 0;
  const latest = history[history.length - 1];
  const cpuSeries = history.map((h) => h.cpu);
  const memSeries = history.map((h) => h.mem);
  const netSentSeries = history.map((h) => h.netSentRate);
  const netRecvSeries = history.map((h) => h.netRecvRate);
  const diskReadSeries = history.map((h) => h.diskReadRate);
  const diskWriteSeries = history.map((h) => h.diskWriteRate);
  const cpuPeak = cpuSeries.length > 0 ? Math.max(...cpuSeries) : d?.cpu_percent ?? 0;

  return (
    <section id="monitoring" aria-labelledby="server-monitoring-heading" className="space-y-5">
      <div className="cc-surface flex flex-col gap-3 rounded-2xl px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm">
            <Server className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 id="server-monitoring-heading" className="text-base font-bold text-slate-900 dark:text-white">
                Server Monitor
              </h2>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                  paused
                    ? "bg-amber-50 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300"
                    : "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
                }`}
              >
                {paused ? "Paused" : "Live Stream"}
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              {d ? `${d.hostname} · ${d.os_version}` : "Real-time Windows host telemetry, services, and storage."}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Telemetry refresh interval"
            value={intervalMs}
            onChange={(e) => setIntervalMs(Number(e.target.value))}
            className="cc-input h-9 w-auto cursor-pointer py-1 pr-7 pl-2.5 text-xs"
          >
            <option value={3000}>Every 3s</option>
            <option value={5000}>Every 5s</option>
            <option value={15000}>Every 15s</option>
            <option value={30000}>Every 30s</option>
          </select>

          <button
            type="button"
            onClick={() => setPaused((p) => !p)}
            className="cc-btn-secondary h-9 px-3 py-1.5 text-xs"
          >
            {paused ? <Play className="h-3.5 w-3.5 text-emerald-600" /> : <Pause className="h-3.5 w-3.5 text-amber-600" />}
            <span>{paused ? "Resume" : "Pause"}</span>
          </button>

          <button
            type="button"
            disabled={storeCheckMut.isPending}
            onClick={() => storeCheckMut.mutate()}
            className="cc-btn-secondary h-9 px-3 py-1.5 text-xs"
          >
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
            <span>{storeCheckMut.isPending ? "Checking..." : "Check Integrity"}</span>
          </button>

          <button type="button" onClick={refreshAll} className="cc-btn-secondary h-9 px-3 py-1.5 text-xs">
            <RefreshCw className={`h-3.5 w-3.5 ${deviceQuery.isFetching ? "animate-spin text-blue-600" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {highDiskVolumes.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-xs text-rose-800 dark:border-rose-400/30 dark:bg-rose-500/15 dark:text-rose-200"
        >
          <div className="flex items-center gap-2.5">
            <AlertTriangle className="h-4 w-4 shrink-0 text-rose-600 dark:text-rose-400" />
            <span className="font-semibold">
              Low Disk Space Alert:{" "}
              {highDiskVolumes
                .map((v) => `${v.mountpoint} (${Math.round(v.used_percent)}% full · ${formatBytes(v.free_bytes)} free)`)
                .join(", ")}
            </span>
          </div>
        </div>
      )}

      {storeCheckResult && (
        <div
          role="status"
          className={`flex flex-wrap items-center justify-between gap-2 rounded-2xl border px-4 py-3 text-xs font-medium ${
            storeCheckResult.ok
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-800 dark:text-emerald-200"
              : "border-rose-500/30 bg-rose-500/10 text-rose-800 dark:text-rose-200"
          }`}
        >
          <span>
            Integrity check: SQLite quick_check={storeCheckResult.sqlite_integrity} · FS={storeCheckResult.filesystem ?? "NTFS"} · WAL=
            {formatBytes(storeCheckResult.wal_size_bytes)}
          </span>
          <span className="font-mono text-[11px]">{formatDateTime(storeCheckResult.checked_at)}</span>
        </div>
      )}

      {deviceQuery.isError ? (
        <ErrorBanner
          message={deviceQuery.error instanceof ApiError ? deviceQuery.error.detail : "Unable to load host telemetry."}
          onRetry={() => void deviceQuery.refetch()}
        />
      ) : deviceQuery.isPending || !d ? (
        <LoadingState label="Sampling host telemetry..." />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
            <div className="cc-surface flex flex-col justify-between gap-4 rounded-2xl p-5">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-1.5 text-xs font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
                    <Cpu className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" />
                    <span>CPU Load</span>
                  </div>
                  <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                    {d.cpu_cores_physical ? `${d.cpu_cores_physical}P / ` : ""}
                    {d.cpu_cores_logical ?? 1} logical cores
                  </p>
                  <p className="mt-0.5 font-mono text-xs font-medium text-slate-700 dark:text-slate-300">
                    Clock: {formatClockGhz(d.cpu_freq_mhz)} · Peak {Math.round(cpuPeak)}%
                  </p>
                </div>
                <RingGauge percent={d.cpu_percent} size={80} strokeWidth={7} label={`${Math.round(d.cpu_percent)}%`} />
              </div>
              <LiveSparkline
                values={cpuSeries}
                max={100}
                height={48}
                stroke="#2563eb"
                fill="rgba(37, 99, 235, 0.12)"
                ariaLabel="CPU usage over time"
              />
            </div>

            <div className="cc-surface flex flex-col justify-between gap-4 rounded-2xl p-5">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-1.5 text-xs font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
                    <MemoryStick className="h-3.5 w-3.5 text-sky-600 dark:text-sky-400" />
                    <span>Memory</span>
                  </div>
                  <p className="mt-2 text-xs font-semibold text-slate-900 dark:text-white">
                    {formatBytes(d.memory_used_bytes)} / {formatBytes(d.memory_total_bytes)}
                  </p>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    Free: {formatBytes(d.memory_available_bytes ?? Math.max(0, d.memory_total_bytes - d.memory_used_bytes))}
                    {d.swap_total_bytes ? ` · Swap ${Math.round(d.swap_percent ?? 0)}%` : ""}
                  </p>
                </div>
                <RingGauge percent={memPct} size={80} strokeWidth={7} label={`${Math.round(memPct)}%`} />
              </div>
              <LiveSparkline
                values={memSeries}
                max={100}
                height={48}
                stroke="#0ea5e9"
                fill="rgba(14, 165, 233, 0.12)"
                ariaLabel="Memory usage over time"
              />
            </div>

            <div className="cc-surface flex flex-col justify-between gap-4 rounded-2xl p-5">
              <div>
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5 text-xs font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
                    <Network className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
                    <span>Network Live</span>
                  </div>
                  <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-[10px] font-semibold text-slate-600 dark:bg-white/[0.06] dark:text-slate-300">
                    {d.active_connections ?? 0} TCP
                  </span>
                </div>
                <div className="mt-2.5 grid grid-cols-2 gap-2 text-xs">
                  <div className="cc-surface-subtle rounded-lg px-2.5 py-1.5">
                    <span className="block text-[10px] font-semibold text-blue-600 dark:text-blue-400">UP SPEED</span>
                    <span className="font-mono font-bold text-slate-900 dark:text-white">
                      {formatRate(latest?.netSentRate ?? 0)}
                    </span>
                  </div>
                  <div className="cc-surface-subtle rounded-lg px-2.5 py-1.5">
                    <span className="block text-[10px] font-semibold text-emerald-600 dark:text-emerald-400">DOWN SPEED</span>
                    <span className="font-mono font-bold text-slate-900 dark:text-white">
                      {formatRate(latest?.netRecvRate ?? 0)}
                    </span>
                  </div>
                </div>
              </div>
              <DualSparkline
                primary={netSentSeries}
                secondary={netRecvSeries}
                height={48}
                ariaLabel="Live network throughput"
              />
            </div>

            <div className="cc-surface flex flex-col justify-between gap-3 rounded-2xl p-5">
              <div>
                <div className="flex items-center gap-1.5 text-xs font-semibold tracking-wide text-slate-500 uppercase dark:text-slate-400">
                  <Clock className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" />
                  <span>Uptime & Power</span>
                </div>
                <p className="mt-2.5 text-xl font-bold tracking-tight text-slate-900 dark:text-white">
                  {formatDurationSeconds(d.uptime_seconds ?? 0)}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                  Boot: {formatDateTime(d.boot_time)}
                </p>
              </div>
              <div className="space-y-1.5 text-xs">
                <div className="cc-surface-subtle flex items-center justify-between rounded-lg px-2.5 py-1.5">
                  <span className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
                    {d.battery_percent !== null && d.battery_percent !== undefined ? (
                      <BatteryCharging className="h-3.5 w-3.5 text-emerald-600" />
                    ) : (
                      <PlugZap className="h-3.5 w-3.5 text-blue-600" />
                    )}
                    <span>Power</span>
                  </span>
                  <span className="font-semibold text-slate-900 dark:text-white">
                    {d.battery_percent !== null && d.battery_percent !== undefined
                      ? `${Math.round(d.battery_percent)}% ${d.power_plugged ? "(AC)" : "(Battery)"}`
                      : "AC Mains"}
                  </span>
                </div>
                <div className="cc-surface-subtle flex items-center justify-between rounded-lg px-2.5 py-1.5">
                  <span className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
                    <Database className="h-3.5 w-3.5 text-blue-600" />
                    <span>SQLite {d.sqlite_version}</span>
                  </span>
                  <span className="font-mono font-medium text-slate-800 dark:text-slate-200">
                    WAL {formatBytes(d.wal_size_bytes)}
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div className="cc-surface rounded-2xl p-5">
            <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                  System Services & Tunnel Health
                </h3>
              </div>
              <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                Sampled {formatDateTime(d.sampled_at)}
              </span>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
              {(d.services ?? [{ name: "CrownCloud", label: "CrownCloud API", status: d.service_status }]).map((svc) => {
                const ok = svc.status === "running";
                return (
                  <div
                    key={svc.name}
                    className={`flex items-center justify-between gap-2 rounded-xl border px-3.5 py-3 ${
                      ok
                        ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-800 dark:border-emerald-400/25 dark:bg-emerald-500/15 dark:text-emerald-200"
                        : "border-rose-500/25 bg-rose-500/10 text-rose-800 dark:border-rose-400/25 dark:bg-rose-500/15 dark:text-rose-200"
                    }`}
                  >
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold">{svc.label}</p>
                      <p className="mt-0.5 font-mono text-[10px] uppercase opacity-80">{svc.status}</p>
                    </div>
                    {ok ? <CheckCircle2 className="h-4 w-4 shrink-0" /> : <XCircle className="h-4 w-4 shrink-0" />}
                  </div>
                );
              })}

              <div
                className={`flex items-center justify-between gap-2 rounded-xl border px-3.5 py-3 ${
                  d.tunnel_ready
                    ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-800 dark:border-emerald-400/25 dark:bg-emerald-500/15 dark:text-emerald-200"
                    : "border-amber-500/25 bg-amber-500/10 text-amber-800 dark:border-amber-400/25 dark:bg-amber-500/15 dark:text-amber-200"
                }`}
              >
                <div className="min-w-0">
                  <p className="truncate text-xs font-semibold">HTTPS Proxy Probe</p>
                  <p className="mt-0.5 font-mono text-[10px] uppercase opacity-80">
                    {d.tunnel_ready === null ? "unconfigured" : d.tunnel_ready ? "ready" : "offline"}
                  </p>
                </div>
                {d.tunnel_ready ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                ) : (
                  <Activity className="h-4 w-4 shrink-0" />
                )}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <div className="cc-surface space-y-4 rounded-2xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Per-Core CPU Matrix</h3>
                </div>
                <span className="font-mono text-xs text-slate-500 dark:text-slate-400">
                  API Process: {formatBytes(d.process_rss_bytes ?? 0)} · {d.process_threads ?? 0} threads
                </span>
              </div>

              {d.cpu_per_core && d.cpu_per_core.length > 0 ? (
                <CoreHeatmapBars cores={d.cpu_per_core} />
              ) : (
                <p className="text-xs text-slate-500">Per-core metrics unavailable.</p>
              )}

              <div className="grid grid-cols-2 gap-3 pt-1 text-xs sm:grid-cols-3">
                <div className="cc-surface-subtle rounded-xl p-3">
                  <span className="block text-[10px] font-semibold text-slate-500 uppercase">API Uptime</span>
                  <span className="mt-0.5 block font-mono font-semibold text-slate-900 dark:text-white">
                    {formatDurationSeconds(d.process_uptime_seconds ?? 0)}
                  </span>
                </div>
                <div className="cc-surface-subtle rounded-xl p-3">
                  <span className="block text-[10px] font-semibold text-slate-500 uppercase">App Sent / Recv</span>
                  <span className="mt-0.5 block font-mono font-semibold text-slate-900 dark:text-white">
                    ↑ {formatBytes(d.app_bytes_sent)} · ↓ {formatBytes(d.app_bytes_received)}
                  </span>
                </div>
                <div className="cc-surface-subtle col-span-2 rounded-xl p-3 sm:col-span-1">
                  <span className="block text-[10px] font-semibold text-slate-500 uppercase">Host Net Total</span>
                  <span className="mt-0.5 block font-mono font-semibold text-slate-900 dark:text-white">
                    ↑ {formatBytes(d.machine_net_bytes_sent)} · ↓ {formatBytes(d.machine_net_bytes_recv)}
                  </span>
                </div>
              </div>
            </div>

            <div className="cc-surface space-y-4 rounded-2xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <HardDrive className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                    Storage Volumes & Disk I/O
                  </h3>
                </div>
                <span className="font-mono text-xs text-slate-500 dark:text-slate-400">
                  R {formatRate(latest?.diskReadRate ?? 0)} · W {formatRate(latest?.diskWriteRate ?? 0)}
                </span>
              </div>

              <div className="space-y-2.5">
                {(d.volumes ?? []).map((vol) => {
                  const pct = Math.min(100, Math.round(vol.used_percent));
                  const barCls =
                    pct >= 85 ? "bg-rose-500" : pct >= 70 ? "bg-amber-500" : "bg-blue-600 dark:bg-blue-500";
                  return (
                    <div key={vol.mountpoint} className="cc-surface-subtle rounded-xl p-3.5">
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-bold text-slate-900 dark:text-white">{vol.mountpoint}</span>
                          <span className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-600 dark:bg-white/10 dark:text-slate-300">
                            {vol.fstype}
                          </span>
                        </div>
                        <span className="font-mono text-slate-600 dark:text-slate-300">
                          {formatBytes(vol.used_bytes)} / {formatBytes(vol.total_bytes)} ({pct}%)
                        </span>
                      </div>
                      <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
                        <div className={`h-full rounded-full transition-all duration-300 ${barCls}`} style={{ width: `${pct}%` }} />
                      </div>
                      <p className="mt-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                        Free: <strong className="text-slate-700 dark:text-slate-200">{formatBytes(vol.free_bytes)}</strong>
                      </p>
                    </div>
                  );
                })}
              </div>

              <DualSparkline
                primary={diskReadSeries}
                secondary={diskWriteSeries}
                height={44}
                primaryStroke="#2563eb"
                secondaryStroke="#f59e0b"
                ariaLabel="Live disk read and write throughput"
              />
            </div>
          </div>

          {d.network_interfaces && d.network_interfaces.length > 0 && (
            <div className="cc-surface rounded-2xl p-5">
              <div className="mb-3 flex items-center gap-2">
                <Wifi className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Active Network Interfaces</h3>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {d.network_interfaces.map((nic) => (
                  <div key={`${nic.name}-${nic.ipv4}`} className="cc-surface-subtle flex items-center justify-between rounded-xl px-4 py-3">
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold text-slate-900 dark:text-white">{nic.name}</p>
                      <p className="mt-0.5 font-mono text-xs text-slate-500 dark:text-slate-400">{nic.ipv4}</p>
                    </div>
                    <span className="shrink-0 rounded-lg bg-emerald-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                      {nic.speed_mbps > 0 ? `${nic.speed_mbps} Mbps` : "UP"}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}

      <div className="cc-surface space-y-3 rounded-2xl p-5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2">
            <Terminal className="h-4 w-4 text-blue-600 dark:text-blue-400" />
            <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Live Server Logs</h3>
            {logsQuery.data && (
              <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                ({formatBytes(logsQuery.data.file_size_bytes)})
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-xl border border-slate-200/90 bg-slate-100/80 p-0.5 text-xs dark:border-white/10 dark:bg-slate-950/70">
              {(
                [
                  { id: "api", label: "API" },
                  { id: "caddy", label: "Caddy" },
                  { id: "audit", label: "Audit" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setLogSource(tab.id)}
                  className={`cursor-pointer rounded-lg px-2.5 py-1 font-semibold transition-colors ${
                    logSource === tab.id
                      ? "bg-white text-blue-600 shadow-xs dark:bg-slate-800 dark:text-blue-300"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            <input
              type="search"
              value={logFilter}
              onChange={(e) => setLogFilter(e.target.value)}
              placeholder="Filter logs..."
              className="cc-input h-8 w-40 py-1 text-xs"
            />
            <button
              type="button"
              onClick={() => void logsQuery.refetch()}
              className="cc-btn-secondary h-8 px-2.5 text-xs"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${logsQuery.isFetching ? "animate-spin" : ""}`} />
            </button>
          </div>
        </div>

        <div className="max-h-72 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3.5 font-mono text-[11px] leading-relaxed text-slate-200">
          {logsQuery.isPending ? (
            <p className="text-slate-400">Loading server logs...</p>
          ) : filteredLogLines.length === 0 ? (
            <p className="text-slate-500">No log entries matching filter.</p>
          ) : (
            filteredLogLines.map((line, i) => (
              <div
                key={i}
                className={`whitespace-pre-wrap break-all py-0.5 ${
                  line.toLowerCase().includes("error") || line.toLowerCase().includes("traceback")
                    ? "text-rose-400"
                    : line.toLowerCase().includes("warn")
                      ? "text-amber-300"
                      : "text-slate-200"
                }`}
              >
                {line}
              </div>
            ))
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {backupsQuery.data && (
          <div className="cc-surface rounded-2xl p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Verified Backups</h3>
              <span className="text-xs text-slate-500 dark:text-slate-400">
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
                  <thead className="border-b border-slate-200/80 text-slate-500 dark:border-white/[0.08]">
                    <tr>
                      <th className="py-2 pr-3">Snapshot</th>
                      <th className="py-2 pr-3">Tier</th>
                      <th className="py-2 pr-3">Status</th>
                      <th className="py-2 pr-3">Size</th>
                      <th className="py-2">Completed</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
                    {backupsQuery.data.items.slice(0, 8).map((b) => (
                      <tr key={b.run_id}>
                        <td className="py-2 pr-3 font-mono">{b.snapshot_id}</td>
                        <td className="py-2 pr-3">{b.retention_tier}</td>
                        <td className="py-2 pr-3 font-semibold">{b.status}</td>
                        <td className="py-2 pr-3">
                          {b.object_count ?? 0} · {formatBytes(b.total_bytes)}
                        </td>
                        <td className="py-2">{formatDateTime(b.completed_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {jobsQuery.data && (
          <div className="cc-surface rounded-2xl p-5">
            <div className="mb-3 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Background Jobs</h3>
              {jobsQuery.data.needs_review_count > 0 && (
                <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-900 dark:bg-amber-500/20 dark:text-amber-200">
                  {jobsQuery.data.needs_review_count} needs review
                </span>
              )}
            </div>
            {jobsQuery.data.items.length === 0 ? (
              <p className="text-xs text-slate-500">No background jobs recorded.</p>
            ) : (
              <ul className="divide-y divide-slate-200/70 text-xs dark:divide-white/[0.06]">
                {jobsQuery.data.items.slice(0, 8).map((j) => (
                  <li key={j.run_id} className="flex flex-wrap justify-between gap-2 py-2">
                    <span className="font-mono font-medium text-slate-800 dark:text-slate-200">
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
      </div>
    </section>
  );
}
