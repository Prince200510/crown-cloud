import { useState } from "react";
import { CheckCircle2, ChevronDown, ChevronUp, RotateCcw, ShieldAlert, X, XCircle } from "lucide-react";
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

  return (
    <section
      aria-label="Transfer queue"
      className="cc-surface fixed right-4 bottom-4 z-40 w-[calc(100vw-2rem)] max-w-md rounded-lg shadow-lg"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-3.5 py-2.5 dark:border-slate-800">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Transfers ({activeCount > 0 ? `${activeCount} active` : `${items.length} total`})
          </h2>
        </div>
        <div className="flex items-center gap-1">
          {hasFinished && (
            <button
              type="button"
              onClick={clearFinished}
              className="rounded px-2 py-1 text-xs text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
            >
              Clear finished
            </button>
          )}
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand transfer queue" : "Collapse transfer queue"}
            className="rounded p-1 text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
          >
            {collapsed ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {!collapsed && (
        <ul className="max-h-72 divide-y divide-slate-200 overflow-y-auto dark:divide-slate-800">
          {items.map((item) => {
            const pct =
              item.totalBytes > 0 ? Math.min(100, Math.round((item.uploadedBytes / item.totalBytes) * 100)) : 100;
            const isActive = item.phase === "queued" || item.phase === "uploading" || item.phase === "finalizing";

            return (
              <li key={item.localId} className="px-3.5 py-2.5 text-xs">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium text-slate-900 dark:text-slate-100">{item.displayName}</p>
                    <p className="mt-0.5 text-slate-600 dark:text-slate-400">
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
                    {item.phase === "completed" && <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-label="Completed" />}
                    {item.phase === "quarantined" && <ShieldAlert className="h-4 w-4 text-amber-600" aria-label="Quarantined" />}
                    {item.phase === "failed" && <XCircle className="h-4 w-4 text-red-600" aria-label="Failed" />}
                    {isActive && (
                      <button
                        type="button"
                        onClick={() => cancelTransfer(item.localId)}
                        aria-label={`Cancel ${item.displayName}`}
                        className="rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-red-600 dark:hover:bg-slate-800"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {(item.phase === "failed" || item.phase === "cancelled") && (
                      <button
                        type="button"
                        onClick={() => retryTransfer(item.localId)}
                        aria-label={`Retry ${item.displayName}`}
                        className="rounded p-1 text-blue-600 hover:bg-blue-50 dark:hover:bg-slate-800"
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
                {isActive && (
                  <div className="mt-2 h-1.5 w-full overflow-hidden rounded bg-slate-200 dark:bg-slate-800">
                    <div
                      role="progressbar"
                      aria-valuenow={pct}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      className="h-full bg-blue-600 transition-all"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
