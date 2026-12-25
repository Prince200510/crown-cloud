import { useRef, useState, type DragEvent, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronRight,
  Download,
  Eye,
  File as FileIcon,
  Folder,
  FolderPlus,
  Pencil,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { ApiError, api } from "../../api/client";
import { streamDownloadFile } from "../../api/transfers";
import type { CreateFolderResponse, NodeSortOption, NodeSummary, RootEntry } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime } from "../../app/format";
import { useTransfers } from "../../app/TransferContext";
import { ModalDialog } from "../../components/ModalDialog";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";
import { PreviewModal } from "./PreviewModal";

interface FileExplorerViewProps {
  title: string;
  section: "personal" | "shared";
}

export function FileExplorerView({ title, section }: FileExplorerViewProps) {
  const { user } = useAuth();
  const { enqueueFiles } = useTransfers();
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [selectedRoot, setSelectedRoot] = useState<RootEntry | null>(null);
  const [currentFolderId, setCurrentFolderId] = useState<string | null>(null);
  const [searchInput, setSearchInput] = useState("");
  const [activeSearch, setActiveSearch] = useState("");
  const [sort, setSort] = useState<NodeSortOption>("name_asc");
  const [isDragging, setIsDragging] = useState(false);

  // Blind W-only session-local handles created during this session
  const [blindHandles, setBlindHandles] = useState<CreateFolderResponse[]>([]);

  // Dialog states
  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [renameTarget, setRenameTarget] = useState<NodeSummary | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [trashTarget, setTrashTarget] = useState<NodeSummary | null>(null);
  const [previewTarget, setPreviewTarget] = useState<NodeSummary | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const rootsQuery = useQuery({
    queryKey: ["roots"],
    queryFn: () => api.listRoots(),
  });

  const rootsList =
    section === "personal" ? (rootsQuery.data?.personal ?? []) : (rootsQuery.data?.shared ?? []);

  const isBlindMode = selectedRoot?.effective_mask === "W";
  const activeParentId = currentFolderId ?? selectedRoot?.id ?? null;

  const nodesQuery = useQuery({
    queryKey: ["nodes", activeParentId, activeSearch, sort],
    queryFn: () =>
      api.listNodes({
        parent: activeParentId ?? undefined,
        q: activeSearch || undefined,
        sort,
      }),
    enabled: Boolean(activeParentId) && !isBlindMode,
  });

  const createFolderMut = useMutation({
    mutationFn: (params: { parentId: string; name: string }) =>
      api.createFolder({ parent_id: params.parentId, name: params.name }),
    onSuccess: (created) => {
      setNewFolderOpen(false);
      setNewFolderName("");
      setActionError(null);
      if (created.blind_submission) {
        setBlindHandles((prev) => [created, ...prev]);
      } else {
        void queryClient.invalidateQueries({ queryKey: ["nodes"] });
        void queryClient.invalidateQueries({ queryKey: ["roots"] });
      }
    },
    onError: (err) => {
      setActionError(err instanceof ApiError ? err.detail : "Failed to create folder.");
    },
  });

  const renameMut = useMutation({
    mutationFn: (params: { node: NodeSummary; name: string }) =>
      api.renameNode(params.node.id, params.node.revision, { name: params.name }),
    onSuccess: () => {
      setRenameTarget(null);
      setRenameValue("");
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["nodes"] });
      void queryClient.invalidateQueries({ queryKey: ["roots"] });
    },
    onError: (err) => {
      setActionError(err instanceof ApiError ? err.detail : "Failed to rename item.");
    },
  });

  const trashMut = useMutation({
    mutationFn: (nodeId: string) => api.trashNode(nodeId),
    onSuccess: () => {
      setTrashTarget(null);
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["nodes"] });
      void queryClient.invalidateQueries({ queryKey: ["trash"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (err) => {
      setActionError(err instanceof ApiError ? err.detail : "Failed to move item to Trash.");
    },
  });

  const canWriteHere =
    user?.role === "admin" ||
    selectedRoot?.effective_mask === "W" ||
    selectedRoot?.effective_mask === "RW";

  const handleFilesSelected = (files: FileList | null) => {
    if (!files || files.length === 0 || !activeParentId) return;
    enqueueFiles(activeParentId, Array.from(files));
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    if (!canWriteHere || !activeParentId) return;
    handleFilesSelected(e.dataTransfer.files);
  };

  const handleCreateFolderSubmit = (e: FormEvent) => {
    e.preventDefault();
    const targetParent = activeParentId ?? (user?.role === "admin" ? "root" : null);
    if (!targetParent) return;
    createFolderMut.mutate({ parentId: targetParent, name: newFolderName.trim() });
  };

  if (rootsQuery.isPending) return <LoadingState label={`Loading ${title.toLowerCase()}...`} />;
  if (rootsQuery.isError) {
    const msg = rootsQuery.error instanceof ApiError ? rootsQuery.error.detail : "Failed to load folder roots.";
    return <ErrorBanner message={msg} onRetry={() => void rootsQuery.refetch()} />;
  }

  return (
    <div
      className="space-y-4"
      onDragOver={(e) => {
        if (canWriteHere && activeParentId) {
          e.preventDefault();
          setIsDragging(true);
        }
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={handleDrop}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">{title}</h1>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            {section === "personal"
              ? "Assigned personal root folders."
              : "Explicitly shared entry points."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {(canWriteHere || (user?.role === "admin" && section === "personal")) && (
            <button
              type="button"
              onClick={() => {
                setActionError(null);
                setNewFolderName("");
                setNewFolderOpen(true);
              }}
              className="cc-btn-secondary"
            >
              <FolderPlus className="h-4 w-4" aria-hidden="true" />
              <span>New Folder</span>
            </button>
          )}
          {canWriteHere && activeParentId && (
            <>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="sr-only"
                aria-label="Choose files to upload"
                onChange={(e) => handleFilesSelected(e.target.files)}
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="cc-btn-primary"
              >
                <Upload className="h-4 w-4" aria-hidden="true" />
                <span>Upload Files</span>
              </button>
            </>
          )}
        </div>
      </div>

      {actionError && <ErrorBanner message={actionError} />}

      {isDragging && canWriteHere && activeParentId && (
        <div className="rounded-lg border-2 border-dashed border-blue-600 bg-blue-50 p-6 text-center text-sm font-medium text-blue-700 dark:bg-blue-950/40 dark:text-blue-300">
          Drop files here to start chunked upload
        </div>
      )}

      {/* Root Selector View when no root is opened */}
      {!selectedRoot ? (
        rootsList.length === 0 ? (
          <EmptyState
            title={`No ${section} folders assigned`}
            description={
              user?.role === "admin" && section === "personal"
                ? "Create a top-level folder to begin organizing storage."
                : "Ask an administrator to grant access to a folder."
            }
          />
        ) : (
          <div className="cc-surface overflow-x-auto rounded-lg">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Folder</th>
                  <th className="px-4 py-2.5 font-medium">Access</th>
                  <th className="px-4 py-2.5 text-right font-medium">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {rootsList.map((root) => (
                  <tr key={root.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
                    <td className="px-4 py-3 font-medium text-slate-900 dark:text-slate-100">
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedRoot(root);
                          setCurrentFolderId(root.id);
                          setActiveSearch("");
                          setSearchInput("");
                          setBlindHandles([]);
                        }}
                        className="inline-flex items-center gap-2 hover:text-blue-600 dark:hover:text-blue-400"
                      >
                        <Folder className="h-4 w-4 text-blue-600" aria-hidden="true" />
                        <span>{root.name}</span>
                      </button>
                    </td>
                    <td className="px-4 py-3 text-xs">
                      <span className="rounded bg-slate-100 px-2 py-0.5 font-mono font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                        {root.effective_mask === "W" ? "W (Upload Dropbox)" : root.effective_mask}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedRoot(root);
                          setCurrentFolderId(root.id);
                          setActiveSearch("");
                          setSearchInput("");
                          setBlindHandles([]);
                        }}
                        className="cc-btn-secondary px-2.5 py-1 text-xs"
                      >
                        Open
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      ) : isBlindMode ? (
        /* Blind Write-Only Dropbox Mode (zero directory listing, zero counts, opaque new-folder handles only) */
        <div className="space-y-4">
          <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-sm">
            <button
              type="button"
              onClick={() => {
                setSelectedRoot(null);
                setCurrentFolderId(null);
                setBlindHandles([]);
              }}
              className="text-blue-600 hover:underline dark:text-blue-400"
            >
              {title}
            </button>
            <ChevronRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
            <span className="font-medium text-slate-900 dark:text-slate-100">{selectedRoot.name}</span>
          </nav>

          <div className="cc-surface rounded-lg p-6 text-center">
            <Upload className="mx-auto mb-2 h-7 w-7 text-blue-600" aria-hidden="true" />
            <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Blind Upload Destination: {selectedRoot.name}
            </h2>
            <p className="mx-auto mt-1 max-w-lg text-xs text-slate-600 dark:text-slate-400">
              You have write-only access here. Existing files and folder contents are hidden. Submissions receive a unique suffix automatically.
            </p>
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="cc-btn-primary"
              >
                <Upload className="h-4 w-4" aria-hidden="true" />
                <span>Select Files to Upload</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setActionError(null);
                  setNewFolderName("");
                  setNewFolderOpen(true);
                }}
                className="cc-btn-secondary"
              >
                <FolderPlus className="h-4 w-4" aria-hidden="true" />
                <span>Create Subfolder Handle</span>
              </button>
            </div>
          </div>

          {blindHandles.length > 0 && (
            <div className="cc-surface rounded-lg p-4">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Session Subfolder Handles
              </h3>
              <ul className="mt-2 divide-y divide-slate-200 text-sm dark:divide-slate-800">
                {blindHandles.map((h) => (
                  <li key={h.id} className="flex items-center justify-between py-2">
                    <span className="font-mono text-xs text-slate-800 dark:text-slate-200">{h.name}</span>
                    <button
                      type="button"
                      onClick={() => setCurrentFolderId(h.id)}
                      className={`cc-btn-secondary px-2.5 py-1 text-xs ${
                        activeParentId === h.id ? "border-blue-600 text-blue-600" : ""
                      }`}
                    >
                      {activeParentId === h.id ? "Active target" : "Upload into handle"}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      ) : (
        /* Readable R / RW Folder Browser */
        <div className="space-y-4">
          {/* Breadcrumbs + Search + Sort Toolbar */}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-sm">
              <button
                type="button"
                onClick={() => {
                  setSelectedRoot(null);
                  setCurrentFolderId(null);
                  setActiveSearch("");
                  setSearchInput("");
                }}
                className="text-blue-600 hover:underline dark:text-blue-400"
              >
                {title}
              </button>
              {(nodesQuery.data?.breadcrumbs ?? [{ id: selectedRoot.id, name: selectedRoot.name }]).map((crumb) => (
                <span key={crumb.id} className="inline-flex items-center gap-1">
                  <ChevronRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
                  <button
                    type="button"
                    onClick={() => {
                      setCurrentFolderId(crumb.id);
                      setActiveSearch("");
                      setSearchInput("");
                    }}
                    className="font-medium text-slate-800 hover:text-blue-600 dark:text-slate-200 dark:hover:text-blue-400"
                  >
                    {crumb.name}
                  </button>
                </span>
              ))}
            </nav>

            <div className="flex flex-wrap items-center gap-2">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setActiveSearch(searchInput.trim());
                }}
                className="flex items-center gap-1.5"
              >
                <div className="relative">
                  <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                  <input
                    type="search"
                    aria-label="Search files in folder"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="Search..."
                    className="cc-input py-1.5 pl-8 text-xs"
                  />
                </div>
                <button type="submit" className="cc-btn-secondary px-2.5 py-1.5 text-xs">
                  Search
                </button>
              </form>

              <label className="sr-only" htmlFor="node-sort-select">
                Sort items
              </label>
              <select
                id="node-sort-select"
                value={sort}
                onChange={(e) => setSort(e.target.value as NodeSortOption)}
                className="cc-input w-auto py-1.5 text-xs"
              >
                <option value="name_asc">Name (A–Z)</option>
                <option value="name_desc">Name (Z–A)</option>
                <option value="modified_desc">Newest modified</option>
                <option value="modified_asc">Oldest modified</option>
                <option value="size_desc">Largest first</option>
                <option value="size_asc">Smallest first</option>
              </select>
            </div>
          </div>

          {nodesQuery.isPending ? (
            <LoadingState label="Loading folder contents..." />
          ) : nodesQuery.isError ? (
            <ErrorBanner
              message={nodesQuery.error instanceof ApiError ? nodesQuery.error.detail : "Unable to load folder."}
              onRetry={() => void nodesQuery.refetch()}
            />
          ) : nodesQuery.data.items.length === 0 ? (
            <EmptyState
              title={activeSearch ? `No matches for "${activeSearch}"` : "This folder is empty"}
              description={
                canWriteHere
                  ? "Use Upload Files, drag and drop files here, or create a subfolder."
                  : "No readable items are in this folder."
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
                    <th className="px-4 py-2.5 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {nodesQuery.data.items.map((item) => {
                    const canModify = user?.role === "admin" || item.effective_mask === "RW";
                    return (
                      <tr key={item.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
                        <td className="px-4 py-2.5 font-medium text-slate-900 dark:text-slate-100">
                          {item.kind === "folder" ? (
                            <button
                              type="button"
                              onClick={() => {
                                setCurrentFolderId(item.id);
                                setActiveSearch("");
                                setSearchInput("");
                              }}
                              className="inline-flex items-center gap-2 hover:text-blue-600 dark:hover:text-blue-400"
                            >
                              <Folder className="h-4 w-4 text-blue-600" aria-hidden="true" />
                              <span>{item.name}</span>
                            </button>
                          ) : (
                            <span className="inline-flex items-center gap-2">
                              <FileIcon className="h-4 w-4 text-slate-400" aria-hidden="true" />
                              <span>{item.name}</span>
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-xs text-slate-600 dark:text-slate-400">
                          {item.kind === "file" ? formatBytes(item.byte_count) : "—"}
                        </td>
                        <td className="px-4 py-2.5 text-xs text-slate-600 dark:text-slate-400">
                          {formatDateTime(item.modified_at)}
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex justify-end gap-1">
                            {item.kind === "file" && (
                              <>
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
                              </>
                            )}
                            {canModify && (
                              <>
                                <button
                                  type="button"
                                  aria-label={`Rename ${item.name}`}
                                  onClick={() => {
                                    setActionError(null);
                                    setRenameTarget(item);
                                    setRenameValue(item.name);
                                  }}
                                  className="rounded p-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
                                >
                                  <Pencil className="h-4 w-4" />
                                </button>
                                <button
                                  type="button"
                                  aria-label={`Move ${item.name} to Trash`}
                                  onClick={() => {
                                    setActionError(null);
                                    setTrashTarget(item);
                                  }}
                                  className="rounded p-1.5 text-slate-600 hover:bg-red-50 hover:text-red-600 dark:text-slate-300 dark:hover:bg-red-950/60"
                                >
                                  <Trash2 className="h-4 w-4" />
                                </button>
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* New Folder Dialog */}
      <ModalDialog
        open={newFolderOpen}
        title="Create new folder"
        onClose={() => setNewFolderOpen(false)}
        maxWidthClass="max-w-md"
      >
        <form onSubmit={handleCreateFolderSubmit} className="space-y-4">
          <div>
            <label htmlFor="new-folder-name" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
              Folder name
            </label>
            <input
              id="new-folder-name"
              type="text"
              required
              maxLength={255}
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              className="cc-input"
              placeholder="Documents"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setNewFolderOpen(false)} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" disabled={createFolderMut.isPending} className="cc-btn-primary">
              {createFolderMut.isPending ? "Creating..." : "Create"}
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Rename Dialog (uses If-Match revision) */}
      <ModalDialog
        open={Boolean(renameTarget)}
        title="Rename item"
        onClose={() => setRenameTarget(null)}
        maxWidthClass="max-w-md"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (renameTarget) renameMut.mutate({ node: renameTarget, name: renameValue.trim() });
          }}
          className="space-y-4"
        >
          <div>
            <label htmlFor="rename-input" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
              New name
            </label>
            <input
              id="rename-input"
              type="text"
              required
              maxLength={255}
              value={renameValue}
              onChange={(e) => setRenameValue(e.target.value)}
              className="cc-input"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setRenameTarget(null)} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" disabled={renameMut.isPending} className="cc-btn-primary">
              {renameMut.isPending ? "Saving..." : "Save"}
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Move to Trash Dialog */}
      <ModalDialog
        open={Boolean(trashTarget)}
        title="Move to Trash"
        description={
          trashTarget
            ? `Move "${trashTarget.name}" to Trash? File bytes are retained until an administrator permanently purges it.`
            : undefined
        }
        onClose={() => setTrashTarget(null)}
        maxWidthClass="max-w-md"
      >
        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => setTrashTarget(null)} className="cc-btn-secondary">
            Cancel
          </button>
          <button
            type="button"
            disabled={trashMut.isPending}
            onClick={() => trashTarget && trashMut.mutate(trashTarget.id)}
            className="cc-btn-danger"
          >
            {trashMut.isPending ? "Moving..." : "Move to Trash"}
          </button>
        </div>
      </ModalDialog>

      <PreviewModal node={previewTarget} onClose={() => setPreviewTarget(null)} />
    </div>
  );
}
