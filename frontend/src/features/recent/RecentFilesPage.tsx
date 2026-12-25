import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Eye, File as FileIcon, FileImage, FileText, FileVideo } from "lucide-react";
import { ApiError, api } from "../../api/client";
import { streamDownloadFile } from "../../api/transfers";
import type { NodeSummary } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime } from "../../app/format";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";
import { PreviewModal } from "../files/PreviewModal";

function pickIcon(mime: string | null) {
  const m = (mime ?? "").toLowerCase();
  if (m.startsWith("image/")) return { Icon: FileImage, cls: "text-emerald-600 dark:text-emerald-400" };
  if (m.startsWith("video/")) return { Icon: FileVideo, cls: "text-blue-600 dark:text-blue-400" };
  if (m === "application/pdf" || m.startsWith("text/")) return { Icon: FileText, cls: "text-rose-600 dark:text-rose-400" };
  return { Icon: FileIcon, cls: "text-indigo-500 dark:text-indigo-400" };
}

export function RecentFilesPage() {
  const { user } = useAuth();
  const [previewTarget, setPreviewTarget] = useState<NodeSummary | null>(null);
  const isWriteOnly = user?.role !== "admin" && user?.capability_mask === "W";

  const query = useQuery({
    queryKey: ["recent"],
    queryFn: () => api.listRecent(),
    enabled: !isWriteOnly,
  });

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
          Recent Files
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Recently modified files across your drive. Click any file to preview or download.
        </p>
      </div>

      {isWriteOnly ? (
        <EmptyState
          title="Read permission required"
          description="Write-only accounts cannot view existing or recently modified files."
        />
      ) : query.isPending ? (
        <LoadingState label="Loading recent files..." />
      ) : query.isError ? (
        <ErrorBanner
          message={query.error instanceof ApiError ? query.error.detail : "Failed to load recent files."}
          onRetry={() => void query.refetch()}
        />
      ) : query.data.items.length === 0 ? (
        <EmptyState title="No recent files" description="Files you have read access to will appear here." />
      ) : (
        <div className="cc-surface overflow-hidden rounded-2xl">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200/80 bg-slate-50/70 text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:border-white/[0.07] dark:bg-slate-950/50 dark:text-slate-400">
                <tr>
                  <th className="px-5 py-3">Name</th>
                  <th className="px-5 py-3">Size</th>
                  <th className="px-5 py-3">Modified</th>
                  <th className="px-5 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
                {query.data.items.map((item) => {
                  const { Icon, cls } = pickIcon(item.detected_mime);
                  return (
                    <tr
                      key={item.id}
                      onClick={() => setPreviewTarget(item)}
                      className="cursor-pointer transition-colors hover:bg-indigo-50/50 dark:hover:bg-white/[0.04]"
                    >
                      <td className="px-5 py-3.5 font-medium text-slate-900 dark:text-slate-100">
                        <span className="inline-flex items-center gap-3">
                          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-100 dark:bg-white/[0.06]">
                            <Icon className={`h-4 w-4 ${cls}`} aria-hidden="true" />
                          </span>
                          <span className="truncate">{item.name}</span>
                        </span>
                      </td>
                      <td className="px-5 py-3.5 text-xs text-slate-500 dark:text-slate-400">
                        {formatBytes(item.byte_count)}
                      </td>
                      <td className="px-5 py-3.5 text-xs text-slate-500 dark:text-slate-400">
                        {formatDateTime(item.modified_at)}
                      </td>
                      <td className="px-5 py-3.5" onClick={(e) => e.stopPropagation()}>
                        <div className="flex justify-end gap-1">
                          <button
                            type="button"
                            aria-label={`Preview ${item.name}`}
                            onClick={() => setPreviewTarget(item)}
                            className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-indigo-50 hover:text-indigo-600 dark:text-slate-400 dark:hover:bg-indigo-500/15 dark:hover:text-indigo-300"
                          >
                            <Eye className="h-4 w-4" />
                          </button>
                          <button
                            type="button"
                            aria-label={`Download ${item.name}`}
                            onClick={() => void streamDownloadFile(item.id, item.name)}
                            className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-emerald-50 hover:text-emerald-600 dark:text-slate-400 dark:hover:bg-emerald-500/15 dark:hover:text-emerald-300"
                          >
                            <Download className="h-4 w-4" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <PreviewModal node={previewTarget} onClose={() => setPreviewTarget(null)} />
    </div>
  );
}
