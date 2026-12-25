import { useState } from "react";
import { createPortal } from "react-dom";
import { CheckCircle2, ChevronDown, ChevronUp, RotateCcw, ShieldAlert, UploadCloud, X, XCircle } from "lucide-react";
import { formatBytes } from "../app/format";
import { useTransfers } from "../app/TransferContext";

export function TransferQueuePanel() {
  const { items, cancelTransfer, retryTransfer, clearFinished } = useTransfers();
  const [collapsed, setCollapsed] = useState(false);

  if (items.length === 0) return null;

  const activeCount = items.filter(
    (it) => it.phase === "queued" || it.phase === "uploading" || it.phase === "finalizing",
  ).length;
  const hasFinished = items.length > activeCount;

  return createPortal(
    <section
      aria-label="Transfer queue"
      className="cc-surface fixed right-4 bottom-4 z-40 w-[calc(100vw-2rem)] max-w-md overflow-hidden rounded-2xl shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-slate-200/80 px-4 py-3 dark:border-white/[0.08]">
        <div className="flex items-center gap-2.5">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600 dark:bg-indigo-500/15 dark:text-indigo-400">
            <UploadCloud className="h-4 w-4" aria-hidden="true" />
          </div>
          <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
            Transfers ({activeCount > 0 ? `${activeCount} active` : `${items.length} total`})
          </h2>
        </div>
        <div className="flex items-center gap-1">
          {hasFinished && (
            <button
              type="button"
              onClick={clearFinished}
              className="cursor-pointer rounded-lg px-2.5 py-1 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-white/10 dark:hover:text-white"
            >
              Clear finished
            </button>
          )}
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand transfer queue" : "Collapse transfer queue"}
            className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-white/10"
          >
            {collapsed ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {!collapsed && (
        <ul className="max-h-72 divide-y divide-slate-200/70 overflow-y-auto dark:divide-white/[0.06]">
          {items.map((item) => {
            const pct =
              item.totalBytes > 0 ? Math.min(100, Math.round((item.uploadedBytes / item.totalBytes) * 100)) : 100;
            const isActive = item.phase === "queued" || item.phase === "uploading" || item.phase === "finalizing";

            return (
              <li key={item.localId} className="px-4 py-3 text-xs">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-semibold text-slate-900 dark:text-slate-100">{item.displayName}</p>
                    <p className="mt-0.5 text-slate-500 dark:text-slate-400">
                      {item.phase === "uploading" && `${formatBytes(item.uploadedBytes)} / ${formatBytes(item.totalBytes)} (${pct}%)`}
                      {item.phase === "queued" && "Queued..."}
                      {item.phase === "finalizing" && "Verifying SHA-256 & local malware scan..."}
                      {item.phase === "completed" && `Committed (${formatBytes(item.totalBytes)})`}
                      {item.phase === "quarantined" && (item.errorMessage ?? "Quarantined")}
                      {item.phase === "failed" && (item.errorMessage ?? "Upload failed")}
                      {item.phase === "cancelled" && "Cancelled"}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {item.phase === "completed" && <CheckCircle2 className="h-4 w-4 text-emerald-500" aria-label="Completed" />}
                    {item.phase === "quarantined" && <ShieldAlert className="h-4 w-4 text-amber-500" aria-label="Quarantined" />}
                    {item.phase === "failed" && <XCircle className="h-4 w-4 text-rose-500" aria-label="Failed" />}
                    {isActive && (
                      <button
                        type="button"
                        onClick={() => cancelTransfer(item.localId)}
                        aria-label={`Cancel ${item.displayName}`}
                        className="cursor-pointer rounded-lg p-1 text-slate-400 transition-colors hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-500/15"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {(item.phase === "failed" || item.phase === "cancelled") && (
                      <button
                        type="button"
                        onClick={() => retryTransfer(item.localId)}
                        aria-label={`Retry ${item.displayName}`}
                        className="cursor-pointer rounded-lg p-1 text-indigo-600 transition-colors hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-500/15"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
                {isActive && (
                  <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
                    <div
                      role="progressbar"
                      aria-valuenow={pct}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      className="h-full rounded-full bg-blue-600 transition-all duration-200 dark:bg-blue-500"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>,
    document.body,
  );
}
