import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Folder, HardDrive } from "lucide-react";
import { api } from "../../api/client";
import { ModalDialog } from "../../components/ModalDialog";
import { LoadingState } from "../../components/StateViews";

export function FolderPickerDialog({
  open,
  mode,
  rootId,
  itemCount,
  isBusy,
  onClose,
  onConfirm,
}: {
  open: boolean;
  mode: "move" | "copy";
  rootId: string;
  itemCount: number;
  isBusy: boolean;
  onClose: () => void;
  onConfirm: (destinationFolderId: string) => void;
}) {
  const [browseId, setBrowseId] = useState(rootId);

  useEffect(() => {
    if (open) {
      setBrowseId(rootId);
    }
  }, [open, rootId]);

  const query = useQuery({
    queryKey: ["folder-picker", browseId],
    queryFn: () => api.listNodes({ parent: browseId, sort: "name_asc", limit: 100 }),
    enabled: open && Boolean(browseId),
  });

  const folders = (query.data?.items ?? []).filter((i) => i.kind === "folder");
  const crumbs = query.data?.breadcrumbs ?? [];

  return (
    <ModalDialog
      open={open}
      title={mode === "move" ? `Move ${itemCount} item(s)` : `Copy ${itemCount} item(s)`}
      description="Navigate to the destination folder and confirm."
      onClose={onClose}
      maxWidthClass="max-w-lg"
    >
      <div className="space-y-4">
        <div className="cc-surface-subtle flex flex-wrap items-center gap-1 rounded-xl px-3 py-2 text-xs">
          {crumbs.map((c, idx) => (
            <span key={c.id} className="inline-flex items-center gap-1">
              {idx > 0 && <ChevronRight className="h-3.5 w-3.5 text-slate-400" />}
              <button
                type="button"
                onClick={() => setBrowseId(c.id)}
                className="inline-flex cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold text-slate-700 hover:bg-slate-200/70 hover:text-blue-600 dark:text-slate-200 dark:hover:bg-white/10"
              >
                {idx === 0 && <HardDrive className="h-3 w-3" />}
                <span>{c.name}</span>
              </button>
            </span>
          ))}
        </div>

        <div className="max-h-64 overflow-y-auto rounded-xl border border-slate-200/80 dark:border-white/10">
          {query.isPending ? (
            <LoadingState label="Loading folders..." />
          ) : folders.length === 0 ? (
            <p className="px-4 py-8 text-center text-xs text-slate-500 dark:text-slate-400">
              No subfolders inside this directory.
            </p>
          ) : (
            <ul className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
              {folders.map((f) => (
                <li key={f.id}>
                  <button
                    type="button"
                    onClick={() => setBrowseId(f.id)}
                    className="flex w-full cursor-pointer items-center justify-between gap-2 px-3.5 py-2.5 text-left text-sm font-medium text-slate-800 transition-colors hover:bg-blue-50 dark:text-slate-100 dark:hover:bg-blue-500/15"
                  >
                    <span className="flex min-w-0 items-center gap-2.5">
                      <Folder className="h-4 w-4 shrink-0 text-blue-600 dark:text-blue-400" />
                      <span className="truncate">{f.name}</span>
                    </span>
                    <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className="cc-btn-secondary">
            Cancel
          </button>
          <button
            type="button"
            disabled={isBusy}
            onClick={() => onConfirm(browseId)}
            className="cc-btn-primary"
          >
            {isBusy
              ? mode === "move"
                ? "Moving..."
                : "Copying..."
              : mode === "move"
                ? "Move here"
                : "Copy here"}
          </button>
        </div>
      </div>
    </ModalDialog>
  );
}
