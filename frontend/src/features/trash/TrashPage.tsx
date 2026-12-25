import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { File as FileIcon, Folder, RotateCcw, Trash2 } from "lucide-react";
import { ApiError, api } from "../../api/client";
import type { TrashItem } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime } from "../../app/format";
import { ModalDialog } from "../../components/ModalDialog";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";

export function TrashPage() {
  const { user, requestFreshAuth } = useAuth();
  const queryClient = useQueryClient();

  const canUseTrash = user?.role === "admin" || user?.capability_mask === "RW";
  const [restoreTarget, setRestoreTarget] = useState<TrashItem | null>(null);
  const [restoreNewName, setRestoreNewName] = useState("");
  const [purgeTarget, setPurgeTarget] = useState<TrashItem | null>(null);
  const [purgeConfirm, setPurgeConfirm] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const query = useQuery({
    queryKey: ["trash"],
    queryFn: () => api.listTrash(),
    enabled: canUseTrash,
  });

  const restoreMut = useMutation({
    mutationFn: (params: { id: string; newName?: string }) =>
      api.restoreTrash(params.id, params.newName ? { new_name: params.newName } : undefined),
    onSuccess: () => {
      setRestoreTarget(null);
      setRestoreNewName("");
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["trash"] });
      void queryClient.invalidateQueries({ queryKey: ["nodes"] });
      void queryClient.invalidateQueries({ queryKey: ["roots"] });
    },
    onError: (err) => {
      setActionError(err instanceof ApiError ? err.detail : "Restore failed.");
    },
  });

  const handlePurgeSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!purgeTarget) return;
    setActionError(null);
    const attemptPurge = () => api.purgeTrash(purgeTarget.id, { confirm_name: purgeConfirm.trim() });
    try {
      await attemptPurge();
      setPurgeTarget(null);
      setPurgeConfirm("");
      void queryClient.invalidateQueries({ queryKey: ["trash"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    } catch (err) {
      if (err instanceof ApiError && err.status === 403 && err.code === "reauth_required") {
        const ok = await requestFreshAuth();
        if (ok) {
          try {
            await attemptPurge();
            setPurgeTarget(null);
            setPurgeConfirm("");
            void queryClient.invalidateQueries({ queryKey: ["trash"] });
          } catch (retryErr) {
            setActionError(retryErr instanceof ApiError ? retryErr.detail : "Permanent purge failed.");
          }
        }
        return;
      }
      setActionError(err instanceof ApiError ? err.detail : "Permanent purge failed.");
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
          Trash
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Trashed items stay recoverable until permanently purged by an administrator.
        </p>
      </div>

      {actionError && <ErrorBanner message={actionError} />}

      {!canUseTrash ? (
        <EmptyState
          title="Read-write permission required"
          description="Only read-write users and administrators can view or restore trashed items."
        />
      ) : query.isPending ? (
        <LoadingState label="Loading Trash..." />
      ) : query.isError ? (
        <ErrorBanner
          message={query.error instanceof ApiError ? query.error.detail : "Failed to load Trash."}
          onRetry={() => void query.refetch()}
        />
      ) : query.data.items.length === 0 ? (
        <EmptyState title="Trash is empty" description="Deleted folders and files will appear here for safe recovery." />
      ) : (
        <div className="cc-surface overflow-hidden rounded-2xl">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200/80 bg-slate-50/70 text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:border-white/[0.07] dark:bg-slate-950/50 dark:text-slate-400">
                <tr>
                  <th className="px-5 py-3">Item</th>
                  <th className="px-5 py-3">Type</th>
                  <th className="px-5 py-3">Size</th>
                  <th className="px-5 py-3">Trashed</th>
                  {user?.role === "admin" && <th className="px-5 py-3">Grants</th>}
                  <th className="px-5 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
                {query.data.items.map((item) => (
                  <tr key={item.id} className="transition-colors hover:bg-slate-50/70 dark:hover:bg-white/[0.03]">
                    <td className="px-5 py-3.5 font-medium text-slate-900 dark:text-slate-100">
                      <span className="inline-flex items-center gap-3">
                        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-500 dark:bg-white/[0.06] dark:text-slate-400">
                          {item.kind === "folder" ? <Folder className="h-4 w-4 text-indigo-500" /> : <FileIcon className="h-4 w-4" />}
                        </span>
                        <span>{item.name}</span>
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-xs">
                      <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-medium text-slate-600 uppercase dark:bg-white/[0.06] dark:text-slate-300">
                        {item.kind}
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-xs text-slate-500 dark:text-slate-400">
                      {formatBytes(item.byte_count)}
                    </td>
                    <td className="px-5 py-3.5 text-xs text-slate-500 dark:text-slate-400">
                      {formatDateTime(item.trashed_at)}
                    </td>
                    {user?.role === "admin" && (
                      <td className="px-5 py-3.5 text-xs text-slate-500 dark:text-slate-400">
                        {item.nested_grants_count !== null ? item.nested_grants_count : "—"}
                      </td>
                    )}
                    <td className="px-5 py-3.5">
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            setActionError(null);
                            setRestoreTarget(item);
                            setRestoreNewName("");
                          }}
                          className="cc-btn-secondary px-3 py-1.5 text-xs"
                        >
                          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Restore</span>
                        </button>
                        {user?.role === "admin" && (
                          <button
                            type="button"
                            onClick={() => {
                              setActionError(null);
                              setPurgeTarget(item);
                              setPurgeConfirm("");
                            }}
                            className="cc-btn-danger px-3 py-1.5 text-xs"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Purge</span>
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <ModalDialog
        open={Boolean(restoreTarget)}
        title="Restore item"
        description={
          restoreTarget
            ? `Restore "${restoreTarget.name}" back to its original folder. Supply a new name if a sibling with that name now exists.`
            : undefined
        }
        onClose={() => setRestoreTarget(null)}
        maxWidthClass="max-w-md"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!restoreTarget) return;
            restoreMut.mutate({ id: restoreTarget.id, newName: restoreNewName.trim() || undefined });
          }}
          className="space-y-4"
        >
          <div>
            <label htmlFor="restore-new-name" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Optional new name
            </label>
            <input
              id="restore-new-name"
              type="text"
              value={restoreNewName}
              onChange={(e) => setRestoreNewName(e.target.value)}
              placeholder={restoreTarget?.name}
              className="cc-input"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setRestoreTarget(null)} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" disabled={restoreMut.isPending} className="cc-btn-primary">
              {restoreMut.isPending ? "Restoring..." : "Restore"}
            </button>
          </div>
        </form>
      </ModalDialog>

      <ModalDialog
        open={Boolean(purgeTarget)}
        title="Permanently purge item"
        description={
          purgeTarget
            ? `This permanently destroys "${purgeTarget.name}" and its stored bytes. Type the exact item name below to confirm.`
            : undefined
        }
        onClose={() => setPurgeTarget(null)}
        maxWidthClass="max-w-md"
      >
        <form onSubmit={handlePurgeSubmit} className="space-y-4">
          <div>
            <label htmlFor="purge-confirm-input" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Type "{purgeTarget?.name}" to confirm
            </label>
            <input
              id="purge-confirm-input"
              type="text"
              required
              value={purgeConfirm}
              onChange={(e) => setPurgeConfirm(e.target.value)}
              className="cc-input"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setPurgeTarget(null)} className="cc-btn-secondary">
              Cancel
            </button>
            <button
              type="submit"
              disabled={!purgeTarget || purgeConfirm.trim() !== purgeTarget.name}
              className="cc-btn-danger"
            >
              Permanently Purge
            </button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
}
