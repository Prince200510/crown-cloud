import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Eye, File as FileIcon } from "lucide-react";
import { ApiError, api } from "../../api/client";
import { streamDownloadFile } from "../../api/transfers";
import type { NodeSummary } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime } from "../../app/format";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";
import { PreviewModal } from "../files/PreviewModal";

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
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">Recent Files</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Recently modified files within your readable folders.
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
        <div className="cc-surface overflow-x-auto rounded-lg">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-400">
              <tr>
                <th className="px-4 py-2.5 font-medium">Name</th>
                <th className="px-4 py-2.5 font-medium">Size</th>
                <th className="px-4 py-2.5 font-medium">Modified</th>
                <th className="px-4 py-2.5 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
              {query.data.items.map((item) => (
                <tr key={item.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
                  <td className="px-4 py-2.5 font-medium text-slate-900 dark:text-slate-100">
                    <span className="inline-flex items-center gap-2">
                      <FileIcon className="h-4 w-4 text-slate-400" aria-hidden="true" />
                      <span>{item.name}</span>
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-xs text-slate-600 dark:text-slate-400">
                    {formatBytes(item.byte_count)}
                  </td>
                  <td className="px-4 py-2.5 text-xs text-slate-600 dark:text-slate-400">
                    {formatDateTime(item.modified_at)}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex justify-end gap-1">
                      <button
                        type="button"
                        aria-label={`Preview ${item.name}`}
                        onClick={() => setPreviewTarget(item)}
                        className="rounded p-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                      >
                        <Eye className="h-4 w-4" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Download ${item.name}`}
                        onClick={() => void streamDownloadFile(item.id, item.name)}
                        className="rounded p-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                      >
                        <Download className="h-4 w-4" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <PreviewModal node={previewTarget} onClose={() => setPreviewTarget(null)} />
    </div>
  );
}
