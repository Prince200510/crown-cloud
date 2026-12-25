import { useEffect, useRef, useState, type DragEvent, type FormEvent, type MouseEvent } from "react";
import { createPortal } from "react-dom";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  Check,
  CheckSquare,
  ChevronRight,
  Copy,
  Download,
  Eye,
  File as FileIcon,
  FileArchive,
  FileAudio,
  FileCode,
  FileImage,
  FilePlus,
  FileText,
  FileVideo,
  Folder,
  FolderInput,
  FolderOpen,
  FolderPlus,
  FolderUp,
  HardDrive,
  LayoutGrid,
  List,
  MoreVertical,
  Pencil,
  RefreshCw,
  Search,
  Share2,
  Square,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { ApiError, api, downloadZipBundle } from "../../api/client";
import { streamDownloadFile } from "../../api/transfers";
import type { CreateFolderResponse, NodeSortOption, NodeSummary, RootEntry } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatBytes, formatDateTime } from "../../app/format";
import { useTransfers } from "../../app/TransferContext";
import { ModalDialog } from "../../components/ModalDialog";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/StateViews";
import { FolderPickerDialog } from "./FolderPickerDialog";
import { PreviewModal } from "./PreviewModal";
import { ShareDialog } from "./ShareDialog";

interface FileExplorerViewProps {
  title: string;
  section: "personal" | "shared";
}

type ViewMode = "grid" | "list";

interface ContextMenuState {
  x: number;
  y: number;
  target: NodeSummary | null;
}

const DRAG_MIME = "application/x-crowncloud-nodes";

function getFileVisual(mime: string | null, name: string) {
  const m = (mime ?? "").toLowerCase();
  const ext = name.includes(".") ? name.split(".").pop()?.toLowerCase() ?? "" : "";
  const badge = ext ? ext.toUpperCase().slice(0, 5) : "FILE";
  if (m.startsWith("image/") || ["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "heic"].includes(ext)) {
    return { Icon: FileImage, badge, color: "text-emerald-600 dark:text-emerald-400", bg: "bg-emerald-50 dark:bg-emerald-500/10" };
  }
  if (m.startsWith("video/") || ["mp4", "webm", "mkv", "mov", "avi"].includes(ext)) {
    return { Icon: FileVideo, badge, color: "text-blue-600 dark:text-blue-400", bg: "bg-blue-50 dark:bg-blue-500/10" };
  }
  if (m.startsWith("audio/") || ["mp3", "wav", "ogg", "flac", "m4a"].includes(ext)) {
    return { Icon: FileAudio, badge, color: "text-pink-600 dark:text-pink-400", bg: "bg-pink-50 dark:bg-pink-500/10" };
  }
  if (m === "application/pdf" || ["pdf", "doc", "docx", "txt", "md", "rtf"].includes(ext)) {
    return { Icon: FileText, badge, color: "text-rose-600 dark:text-rose-400", bg: "bg-rose-50 dark:bg-rose-500/10" };
  }
  if (["zip", "rar", "7z", "tar", "gz"].includes(ext)) {
    return { Icon: FileArchive, badge, color: "text-amber-600 dark:text-amber-400", bg: "bg-amber-50 dark:bg-amber-500/10" };
  }
  if (["js", "ts", "tsx", "jsx", "py", "java", "html", "css", "json", "xml", "sql", "ps1", "sh"].includes(ext)) {
    return { Icon: FileCode, badge, color: "text-sky-600 dark:text-sky-400", bg: "bg-sky-50 dark:bg-sky-500/10" };
  }
  return { Icon: FileIcon, badge, color: "text-blue-600 dark:text-blue-400", bg: "bg-slate-100 dark:bg-slate-800/80" };
}

export function FileExplorerView({ title, section }: FileExplorerViewProps) {
  const { user } = useAuth();
  const { enqueueFiles } = useTransfers();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);

  const [selectedRoot, setSelectedRoot] = useState<RootEntry | null>(null);
  const [currentFolderId, setCurrentFolderId] = useState<string | null>(() => searchParams.get("folder"));
  const [searchInput, setSearchInput] = useState("");
  const [activeSearch, setActiveSearch] = useState("");
  const [sort, setSort] = useState<NodeSortOption>("name_asc");
  const [viewMode, setViewMode] = useState<ViewMode>("grid");
  const [isDraggingExternal, setIsDraggingExternal] = useState(false);
  const [dropTargetFolderId, setDropTargetFolderId] = useState<string | null>(null);

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [blindHandles, setBlindHandles] = useState<CreateFolderResponse[]>([]);
  const [contextMenu, setContextMenu] = useState<ContextMenuState | null>(null);

  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [newFileOpen, setNewFileOpen] = useState(false);
  const [newFileName, setNewFileName] = useState("");
  const [newFileContent, setNewFileContent] = useState("");
  const [renameTarget, setRenameTarget] = useState<NodeSummary | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [trashTargets, setTrashTargets] = useState<NodeSummary[]>([]);
  const [previewTarget, setPreviewTarget] = useState<NodeSummary | null>(null);
  const [shareTarget, setShareTarget] = useState<NodeSummary | null>(null);
  const [pickerState, setPickerState] = useState<{ mode: "move" | "copy"; nodeIds: string[] } | null>(null);
  const [zipBusy, setZipBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  useEffect(() => {
    const paramFolder = searchParams.get("folder");
    if (paramFolder && paramFolder !== currentFolderId) {
      setCurrentFolderId(paramFolder);
      setSelectedIds([]);
      setSearchParams({}, { replace: true });
    }
  }, [searchParams, currentFolderId, setSearchParams]);

  const rootsQuery = useQuery({
    queryKey: ["roots"],
    queryFn: () => api.listRoots(),
  });

  const rootsList =
    section === "personal" ? (rootsQuery.data?.personal ?? []) : (rootsQuery.data?.shared ?? []);

  const singleAutoRoot = section === "personal" && rootsList.length === 1 ? rootsList[0] : null;
  const effectiveRoot = selectedRoot ?? singleAutoRoot;

  const isBlindMode = effectiveRoot?.effective_mask === "W";
  const activeParentId = currentFolderId ?? effectiveRoot?.id ?? null;

  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(null);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setContextMenu(null);
    };
    window.addEventListener("click", close);
    window.addEventListener("scroll", close, true);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("click", close);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("keydown", onKey);
    };
  }, [contextMenu]);

  useEffect(() => {
    if (selectedIds.length === 0) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setSelectedIds([]);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedIds.length]);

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
    mutationFn: async (targets: NodeSummary[]) => {
      if (targets.length === 1 && targets[0]) {
        await api.trashNode(targets[0].id);
      } else {
        await api.bulkTrashNodes(targets.map((t) => t.id));
      }
    },
    onSuccess: () => {
      setTrashTargets([]);
      setSelectedIds([]);
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["nodes"] });
      void queryClient.invalidateQueries({ queryKey: ["trash"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (err) => {
      setActionError(err instanceof ApiError ? err.detail : "Failed to move item(s) to Trash.");
    },
  });

  const moveCopyMut = useMutation({
    mutationFn: async (params: { mode: "move" | "copy"; nodeIds: string[]; destinationId: string }) => {
      if (params.mode === "move") {
        await api.moveNodes(params.nodeIds, params.destinationId);
      } else {
        await api.copyNodes(params.nodeIds, params.destinationId);
      }
    },
    onSuccess: () => {
      setPickerState(null);
      setSelectedIds([]);
      setDropTargetFolderId(null);
      setActionError(null);
      void queryClient.invalidateQueries({ queryKey: ["nodes"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
    onError: (err) => {
      setDropTargetFolderId(null);
      setActionError(err instanceof ApiError ? err.detail : "Operation failed.");
    },
  });

  const canWriteHere =
    user?.role === "admin" ||
    effectiveRoot?.effective_mask === "W" ||
    effectiveRoot?.effective_mask === "RW";

  const openFolder = (folderId: string) => {
    setContextMenu(null);
    setSelectedIds([]);
    setCurrentFolderId(folderId);
    setActiveSearch("");
    setSearchInput("");
  };

  const openRoot = (root: RootEntry) => {
    setContextMenu(null);
    setSelectedIds([]);
    setSelectedRoot(root);
    setCurrentFolderId(root.id);
    setActiveSearch("");
    setSearchInput("");
    setBlindHandles([]);
  };

  const toggleSelect = (id: string, e?: MouseEvent) => {
    if (e) e.stopPropagation();
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const openContextMenuAt = (x: number, y: number, target: NodeSummary | null) => {
    const menuWidth = 228;
    const menuHeight = target ? 290 : 250;
    const clampedX = Math.max(8, Math.min(x, window.innerWidth - menuWidth - 8));
    const clampedY = Math.max(8, Math.min(y, window.innerHeight - menuHeight - 8));
    setContextMenu({ x: clampedX, y: clampedY, target });
  };

  const handleWorkspaceContextMenu = (e: MouseEvent) => {
    if (!effectiveRoot || isBlindMode) return;
    e.preventDefault();
    openContextMenuAt(e.clientX, e.clientY, null);
  };

  const handleItemContextMenu = (e: MouseEvent, item: NodeSummary) => {
    e.preventDefault();
    e.stopPropagation();
    openContextMenuAt(e.clientX, e.clientY, item);
  };

  const handleMoreButtonClick = (e: MouseEvent<HTMLButtonElement>, item: NodeSummary) => {
    e.stopPropagation();
    const rect = e.currentTarget.getBoundingClientRect();
    openContextMenuAt(rect.right - 220, rect.bottom + 6, item);
  };

  const handleFilesSelected = (files: FileList | null) => {
    if (!files || files.length === 0 || !activeParentId) return;
    enqueueFiles(activeParentId, Array.from(files));
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const handleFolderUploadSelected = async (files: FileList | null) => {
    if (!files || files.length === 0 || !activeParentId) return;
    setActionError(null);
    const list = Array.from(files);
    const folderCache = new Map<string, string>();
    folderCache.set("", activeParentId);

    const ensurePath = async (relDir: string): Promise<string> => {
      if (folderCache.has(relDir)) return folderCache.get(relDir)!;
      const parts = relDir.split("/").filter(Boolean);
      let acc = "";
      let parentId = activeParentId;
      for (const part of parts) {
        const nextAcc = acc ? `${acc}/${part}` : part;
        if (folderCache.has(nextAcc)) {
          parentId = folderCache.get(nextAcc)!;
        } else {
          try {
            const created = await api.createFolder({ parent_id: parentId, name: part });
            parentId = created.id;
          } catch (err) {
            if (err instanceof ApiError && err.status === 409) {
              const existing = await api.listNodes({ parent: parentId, limit: 100 });
              const found = existing.items.find(
                (i) => i.kind === "folder" && i.name.toLowerCase() === part.toLowerCase(),
              );
              if (found) parentId = found.id;
              else throw err;
            } else {
              throw err;
            }
          }
          folderCache.set(nextAcc, parentId);
        }
        acc = nextAcc;
      }
      return parentId;
    };

    try {
      const grouped = new Map<string, File[]>();
      for (const f of list) {
        const rel = (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name;
        const segments = rel.split("/");
        const dirPath = segments.length > 1 ? segments.slice(0, -1).join("/") : "";
        const targetId = await ensurePath(dirPath);
        const bucket = grouped.get(targetId) ?? [];
        bucket.push(f);
        grouped.set(targetId, bucket);
      }
      for (const [destId, bucket] of grouped.entries()) {
        enqueueFiles(destId, bucket);
      }
      void queryClient.invalidateQueries({ queryKey: ["nodes"] });
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : "Folder upload failed.");
    } finally {
      if (folderInputRef.current) folderInputRef.current.value = "";
    }
  };

  const handleDragStartNode = (e: DragEvent, item: NodeSummary) => {
    const ids = selectedIds.includes(item.id) ? selectedIds : [item.id];
    e.dataTransfer.setData(DRAG_MIME, JSON.stringify(ids));
    e.dataTransfer.effectAllowed = "move";
  };

  const handleFolderDrop = (e: DragEvent, destFolderId: string) => {
    e.preventDefault();
    e.stopPropagation();
    setDropTargetFolderId(null);
    setIsDraggingExternal(false);
    const raw = e.dataTransfer.getData(DRAG_MIME);
    if (raw) {
      try {
        const ids = JSON.parse(raw) as string[];
        if (ids.length > 0 && !ids.includes(destFolderId)) {
          moveCopyMut.mutate({ mode: "move", nodeIds: ids, destinationId: destFolderId });
        }
      } catch {
      }
      return;
    }
    if (canWriteHere && e.dataTransfer.files.length > 0) {
      enqueueFiles(destFolderId, Array.from(e.dataTransfer.files));
    }
  };

  const handleWorkspaceDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDraggingExternal(false);
    setDropTargetFolderId(null);
    if (e.dataTransfer.types.includes(DRAG_MIME)) return;
    if (!canWriteHere || !activeParentId) return;
    handleFilesSelected(e.dataTransfer.files);
  };

  const handleDownloadZip = async (nodeIds: string[], archiveName: string) => {
    setActionError(null);
    setZipBusy(true);
    try {
      await downloadZipBundle(nodeIds, archiveName);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.detail : "Failed to build ZIP archive.");
    } finally {
      setZipBusy(false);
    }
  };

  const handleCreateFolderSubmit = (e: FormEvent) => {
    e.preventDefault();
    const targetParent = activeParentId ?? (user?.role === "admin" ? "root" : null);
    if (!targetParent) return;
    createFolderMut.mutate({ parentId: targetParent, name: newFolderName.trim() });
  };

  const handleCreateFileSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!activeParentId) return;
    const trimmed = newFileName.trim();
    if (!trimmed) return;
    const fileObj = new File([newFileContent], trimmed, { type: "text/plain" });
    enqueueFiles(activeParentId, [fileObj]);
    setNewFileOpen(false);
    setNewFileName("");
    setNewFileContent("");
    setActionError(null);
  };

  const startRename = (item: NodeSummary) => {
    setContextMenu(null);
    setActionError(null);
    setRenameTarget(item);
    setRenameValue(item.name);
  };

  const startTrash = (item: NodeSummary) => {
    setContextMenu(null);
    setActionError(null);
    setTrashTargets([item]);
  };

  const openNewFolderModal = () => {
    setContextMenu(null);
    setActionError(null);
    setNewFolderName("");
    setNewFolderOpen(true);
  };

  const openNewFileModal = () => {
    setContextMenu(null);
    setActionError(null);
    setNewFileName("");
    setNewFileContent("");
    setNewFileOpen(true);
  };

  if (rootsQuery.isPending) return <LoadingState label={`Loading ${title.toLowerCase()}...`} />;
  if (rootsQuery.isError) {
    const msg = rootsQuery.error instanceof ApiError ? rootsQuery.error.detail : "Failed to load folder roots.";
    return <ErrorBanner message={msg} onRetry={() => void rootsQuery.refetch()} />;
  }

  const allItems = nodesQuery.data?.items ?? [];
  const folderItems = allItems.filter((i) => i.kind === "folder");
  const fileItems = allItems.filter((i) => i.kind === "file");
  const selectedNodes = allItems.filter((i) => selectedIds.includes(i.id));
  const allSelected = allItems.length > 0 && selectedIds.length === allItems.length;

  const contextCanModify =
    contextMenu?.target ? user?.role === "admin" || contextMenu.target.effective_mask === "RW" : false;

  return (
    <div
      className="min-h-[75vh] space-y-5"
      onContextMenu={handleWorkspaceContextMenu}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes(DRAG_MIME)) return;
        if (canWriteHere && activeParentId) {
          e.preventDefault();
          setIsDraggingExternal(true);
        }
      }}
      onDragLeave={() => setIsDraggingExternal(false)}
      onDrop={handleWorkspaceDrop}
    >
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
              {title}
            </h1>
            {effectiveRoot && !isBlindMode && nodesQuery.data && (
              <span className="inline-flex items-center rounded-full bg-blue-50 px-2.5 py-0.5 text-xs font-semibold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300">
                {allItems.length} {allItems.length === 1 ? "item" : "items"}
              </span>
            )}
          </div>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            {section === "personal"
              ? "Click to open or preview, drag onto any folder to move, or right-click for actions."
              : "Explicitly shared entry points."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {(canWriteHere || (user?.role === "admin" && section === "personal")) && (
            <button type="button" onClick={openNewFolderModal} className="cc-btn-secondary">
              <FolderPlus className="h-4 w-4 text-blue-600 dark:text-blue-400" aria-hidden="true" />
              <span>New Folder</span>
            </button>
          )}
          {canWriteHere && activeParentId && !isBlindMode && (
            <button type="button" onClick={openNewFileModal} className="cc-btn-secondary">
              <FilePlus className="h-4 w-4 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
              <span>New File</span>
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
              <input
                ref={folderInputRef}
                type="file"
                multiple
                {...({ webkitdirectory: "", directory: "" } as Record<string, string>)}
                className="sr-only"
                aria-label="Choose folder to upload"
                onChange={(e) => void handleFolderUploadSelected(e.target.files)}
              />
              {!isBlindMode && (
                <button
                  type="button"
                  onClick={() => folderInputRef.current?.click()}
                  className="cc-btn-secondary"
                >
                  <FolderUp className="h-4 w-4 text-blue-600 dark:text-blue-400" aria-hidden="true" />
                  <span className="hidden sm:inline">Upload Folder</span>
                </button>
              )}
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

      {isDraggingExternal && canWriteHere && activeParentId && (
        <div className="flex items-center justify-center gap-3 rounded-2xl border-2 border-dashed border-blue-500 bg-blue-50/80 p-8 text-center text-sm font-semibold text-blue-700 backdrop-blur-sm dark:bg-blue-950/50 dark:text-blue-200">
          <Upload className="h-5 w-5" aria-hidden="true" />
          <span>Drop files anywhere to upload straight into this folder</span>
        </div>
      )}

      {selectedIds.length > 0 && (
        <div className="cc-surface flex flex-wrap items-center justify-between gap-3 rounded-2xl border-blue-500/35 bg-blue-50/80 px-4 py-2.5 dark:border-blue-400/35 dark:bg-blue-950/50">
          <div className="flex items-center gap-2.5">
            <span className="rounded-lg bg-blue-600 px-2.5 py-1 text-xs font-bold text-white">
              {selectedIds.length} selected
            </span>
            <button
              type="button"
              onClick={() => setSelectedIds(allSelected ? [] : allItems.map((i) => i.id))}
              className="cursor-pointer text-xs font-semibold text-blue-700 hover:underline dark:text-blue-300"
            >
              {allSelected ? "Unselect all" : "Select all"}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={zipBusy}
              onClick={() =>
                void handleDownloadZip(
                  selectedIds,
                  selectedNodes.length === 1 && selectedNodes[0] ? `${selectedNodes[0].name}.zip` : "CrownCloud-Selection.zip",
                )
              }
              className="cc-btn-secondary h-8 px-3 text-xs"
            >
              <Archive className="h-3.5 w-3.5 text-emerald-600" />
              <span>{zipBusy ? "Zipping..." : "Download ZIP"}</span>
            </button>
            {canWriteHere && effectiveRoot && (
              <>
                <button
                  type="button"
                  onClick={() => setPickerState({ mode: "move", nodeIds: selectedIds })}
                  className="cc-btn-secondary h-8 px-3 text-xs"
                >
                  <FolderInput className="h-3.5 w-3.5 text-blue-600" />
                  <span>Move</span>
                </button>
                <button
                  type="button"
                  onClick={() => setPickerState({ mode: "copy", nodeIds: selectedIds })}
                  className="cc-btn-secondary h-8 px-3 text-xs"
                >
                  <Copy className="h-3.5 w-3.5 text-sky-600" />
                  <span>Copy</span>
                </button>
                <button
                  type="button"
                  onClick={() => setTrashTargets(selectedNodes)}
                  className="cc-btn-danger h-8 px-3 text-xs"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  <span>Trash</span>
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => setSelectedIds([])}
              aria-label="Clear selection"
              className="cursor-pointer rounded-lg p-1.5 text-slate-500 hover:bg-white/70 dark:text-slate-300 dark:hover:bg-white/10"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}

      {!effectiveRoot ? (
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
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {rootsList.map((root) => (
              <div
                key={root.id}
                role="button"
                tabIndex={0}
                onClick={() => openRoot(root)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    openRoot(root);
                  }
                }}
                className="cc-surface group flex cursor-pointer items-center justify-between gap-3 rounded-2xl p-4 transition-all duration-200 hover:-translate-y-0.5 hover:border-blue-400/70 dark:hover:border-blue-400/50"
              >
                <div className="flex min-w-0 items-center gap-3.5">
                  <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
                    <Folder className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <div className="min-w-0">
                    <p className="truncate font-semibold text-slate-900 dark:text-white">{root.name}</p>
                    <p className="text-xs text-slate-500 dark:text-slate-400">
                      {root.effective_mask === "W" ? "Upload Dropbox" : `${root.effective_mask} access`}
                    </p>
                  </div>
                </div>
                <ChevronRight className="h-4 w-4 shrink-0 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-blue-600" />
              </div>
            ))}
          </div>
        )
      ) : isBlindMode ? (
        <div className="space-y-4">
          <nav aria-label="Breadcrumb" className="cc-surface flex items-center gap-1.5 rounded-2xl px-4 py-2.5 text-sm">
            {!singleAutoRoot && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedRoot(null);
                    setCurrentFolderId(null);
                    setBlindHandles([]);
                  }}
                  className="cursor-pointer font-medium text-blue-600 hover:underline dark:text-blue-400"
                >
                  {title}
                </button>
                <ChevronRight className="h-4 w-4 text-slate-400" aria-hidden="true" />
              </>
            )}
            <span className="font-semibold text-slate-900 dark:text-white">{effectiveRoot.name}</span>
          </nav>

          <div className="cc-surface rounded-2xl p-8 text-center">
            <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
              <Upload className="h-6 w-6" aria-hidden="true" />
            </div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">
              Blind Upload Destination: {effectiveRoot.name}
            </h2>
            <p className="mx-auto mt-1 max-w-lg text-xs text-slate-500 dark:text-slate-400">
              You have write-only access here. Existing files and folder contents are hidden. Submissions receive a unique suffix automatically.
            </p>
            <div className="mt-5 flex flex-wrap justify-center gap-2.5">
              <button type="button" onClick={() => fileInputRef.current?.click()} className="cc-btn-primary">
                <Upload className="h-4 w-4" aria-hidden="true" />
                <span>Select Files to Upload</span>
              </button>
              <button type="button" onClick={openNewFolderModal} className="cc-btn-secondary">
                <FolderPlus className="h-4 w-4" aria-hidden="true" />
                <span>Create Subfolder Handle</span>
              </button>
            </div>
          </div>

          {blindHandles.length > 0 && (
            <div className="cc-surface rounded-2xl p-5">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-white">Session Subfolder Handles</h3>
              <ul className="mt-3 divide-y divide-slate-200/70 text-sm dark:divide-white/[0.07]">
                {blindHandles.map((h) => (
                  <li key={h.id} className="flex items-center justify-between py-2.5">
                    <span className="font-mono text-xs text-slate-800 dark:text-slate-200">{h.name}</span>
                    <button
                      type="button"
                      onClick={() => setCurrentFolderId(h.id)}
                      className={`cc-btn-secondary px-3 py-1 text-xs ${
                        activeParentId === h.id ? "border-blue-500 text-blue-600 dark:text-blue-300" : ""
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
        <div className="space-y-5">
          <div className="cc-surface flex flex-col gap-3 rounded-2xl px-4 py-3 lg:flex-row lg:items-center lg:justify-between">
            <nav aria-label="Breadcrumb" className="flex min-w-0 flex-wrap items-center gap-1 text-sm">
              {!singleAutoRoot && (
                <button
                  type="button"
                  onClick={() => {
                    setSelectedRoot(null);
                    setCurrentFolderId(null);
                    setActiveSearch("");
                    setSearchInput("");
                  }}
                  className="cursor-pointer rounded-lg px-2 py-1 font-medium text-blue-600 transition-colors hover:bg-blue-50 dark:text-blue-400 dark:hover:bg-blue-500/15"
                >
                  {title}
                </button>
              )}
              {(nodesQuery.data?.breadcrumbs ?? [{ id: effectiveRoot.id, name: effectiveRoot.name }]).map(
                (crumb, idx, arr) => {
                  const isLast = idx === arr.length - 1;
                  const isDropOver = dropTargetFolderId === crumb.id;
                  return (
                    <span key={crumb.id} className="inline-flex items-center gap-1">
                      {(!singleAutoRoot || idx > 0) && (
                        <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
                      )}
                      <button
                        type="button"
                        onClick={() => openFolder(crumb.id)}
                        onDragOver={(e) => {
                          if (!isLast && canWriteHere) {
                            e.preventDefault();
                            setDropTargetFolderId(crumb.id);
                          }
                        }}
                        onDragLeave={() => setDropTargetFolderId(null)}
                        onDrop={(e) => !isLast && handleFolderDrop(e, crumb.id)}
                        className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-2 py-1 transition-colors ${
                          isDropOver
                            ? "bg-blue-600 font-semibold text-white"
                            : isLast
                              ? "bg-blue-50 font-semibold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300"
                              : "font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
                        }`}
                      >
                        {idx === 0 && <HardDrive className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
                        <span className="max-w-[14rem] truncate">{crumb.name}</span>
                      </button>
                    </span>
                  );
                },
              )}
            </nav>

            <div className="flex flex-wrap items-center gap-2 lg:flex-nowrap">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setActiveSearch(searchInput.trim());
                }}
                className="flex flex-1 items-center gap-1.5 sm:flex-initial"
              >
                <div className="relative flex-1 sm:w-56 sm:flex-initial">
                  <Search
                    className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-slate-400"
                    aria-hidden="true"
                  />
                  <input
                    type="search"
                    aria-label="Search files in folder"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    placeholder="Search folder..."
                    className="cc-input h-9 py-1.5 pr-3 pl-9 text-xs"
                  />
                </div>
                <button type="submit" className="cc-btn-secondary h-9 shrink-0 px-3 py-1.5 text-xs">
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
                className="cc-input h-9 w-auto shrink-0 cursor-pointer py-1.5 pr-8 pl-3 text-xs"
              >
                <option value="name_asc">Name (A–Z)</option>
                <option value="name_desc">Name (Z–A)</option>
                <option value="modified_desc">Newest modified</option>
                <option value="modified_asc">Oldest modified</option>
                <option value="size_desc">Largest first</option>
                <option value="size_asc">Smallest first</option>
              </select>

              <div className="inline-flex h-9 shrink-0 items-center rounded-xl border border-slate-200/90 bg-slate-100/80 p-0.5 dark:border-white/10 dark:bg-slate-950/70">
                <button
                  type="button"
                  aria-label="Grid view"
                  title="Grid view"
                  onClick={() => setViewMode("grid")}
                  className={`flex h-full cursor-pointer items-center justify-center rounded-lg px-2.5 transition-all ${
                    viewMode === "grid"
                      ? "bg-white text-blue-600 shadow-xs dark:bg-slate-800 dark:text-blue-300"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <LayoutGrid className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  aria-label="List view"
                  title="List view"
                  onClick={() => setViewMode("list")}
                  className={`flex h-full cursor-pointer items-center justify-center rounded-lg px-2.5 transition-all ${
                    viewMode === "list"
                      ? "bg-white text-blue-600 shadow-xs dark:bg-slate-800 dark:text-blue-300"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <List className="h-4 w-4" />
                </button>
              </div>
            </div>
          </div>

          {nodesQuery.isPending ? (
            <LoadingState label="Loading folder contents..." />
          ) : nodesQuery.isError ? (
            <ErrorBanner
              message={nodesQuery.error instanceof ApiError ? nodesQuery.error.detail : "Unable to load folder."}
              onRetry={() => void nodesQuery.refetch()}
            />
          ) : allItems.length === 0 ? (
            <EmptyState
              title={activeSearch ? `No matches for "${activeSearch}"` : "This folder is empty"}
              description={
                canWriteHere
                  ? "Right-click anywhere to create a New Folder or New File, or drag and drop files here."
                  : "No readable items are in this folder."
              }
            />
          ) : viewMode === "grid" ? (
            <div className="space-y-7">
              {folderItems.length > 0 && (
                <section className="space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="text-xs font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">
                      Folders · {folderItems.length}
                    </h2>
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                    {folderItems.map((item) => {
                      const isSelected = selectedIds.includes(item.id);
                      const isDropOver = dropTargetFolderId === item.id;
                      return (
                        <div
                          key={item.id}
                          role="button"
                          tabIndex={0}
                          draggable={canWriteHere}
                          onDragStart={(e) => handleDragStartNode(e, item)}
                          onDragOver={(e) => {
                            if (canWriteHere) {
                              e.preventDefault();
                              e.stopPropagation();
                              setDropTargetFolderId(item.id);
                            }
                          }}
                          onDragLeave={() => setDropTargetFolderId(null)}
                          onDrop={(e) => handleFolderDrop(e, item.id)}
                          onClick={(e) => {
                            if (e.ctrlKey || e.metaKey) {
                              toggleSelect(item.id);
                            } else {
                              openFolder(item.id);
                            }
                          }}
                          onContextMenu={(e) => handleItemContextMenu(e, item)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              openFolder(item.id);
                            }
                          }}
                          className={`cc-surface group relative flex cursor-pointer items-center justify-between gap-2.5 rounded-2xl px-3.5 py-3 transition-all duration-150 select-none hover:-translate-y-0.5 ${
                            isDropOver
                              ? "border-2 border-blue-500 bg-blue-50/80 dark:bg-blue-500/20"
                              : isSelected
                                ? "border-blue-500 bg-blue-50/50 ring-2 ring-blue-500/20 dark:border-blue-400 dark:bg-blue-500/15"
                                : "hover:border-blue-400/70 dark:hover:border-blue-400/50"
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-3">
                            <button
                              type="button"
                              aria-label={`Select ${item.name}`}
                              onClick={(e) => toggleSelect(item.id, e)}
                              className={`flex h-10 w-10 shrink-0 cursor-pointer items-center justify-center rounded-xl transition-colors duration-150 ${
                                isSelected
                                  ? "bg-blue-600 text-white"
                                  : "bg-blue-50 text-blue-600 group-hover:bg-blue-600 group-hover:text-white dark:bg-blue-500/15 dark:text-blue-400 dark:group-hover:bg-blue-600 dark:group-hover:text-white"
                              }`}
                            >
                              {isSelected ? <Check className="h-5 w-5" /> : <Folder className="h-5 w-5" />}
                            </button>
                            <div className="min-w-0">
                              <p
                                title={item.name}
                                className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100"
                              >
                                {item.name}
                              </p>
                              <p className="text-[11px] text-slate-400 dark:text-slate-500">Folder</p>
                            </div>
                          </div>
                          <button
                            type="button"
                            aria-label={`More actions for ${item.name}`}
                            onClick={(e) => handleMoreButtonClick(e, item)}
                            className="shrink-0 cursor-pointer rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/10 dark:hover:text-white"
                          >
                            <MoreVertical className="h-4 w-4" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}

              {fileItems.length > 0 && (
                <section className="space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="text-xs font-semibold tracking-wider text-slate-500 uppercase dark:text-slate-400">
                      Files · {fileItems.length}
                    </h2>
                  </div>
                  <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                    {fileItems.map((item) => {
                      const { Icon, badge, color, bg } = getFileVisual(item.detected_mime, item.name);
                      const isImage = (item.detected_mime ?? "").toLowerCase().startsWith("image/");
                      const isSelected = selectedIds.includes(item.id);
                      return (
                        <div
                          key={item.id}
                          role="button"
                          tabIndex={0}
                          draggable={canWriteHere}
                          onDragStart={(e) => handleDragStartNode(e, item)}
                          onClick={(e) => {
                            if (e.ctrlKey || e.metaKey) {
                              toggleSelect(item.id);
                            } else {
                              setPreviewTarget(item);
                            }
                          }}
                          onContextMenu={(e) => handleItemContextMenu(e, item)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              setPreviewTarget(item);
                            }
                          }}
                          className={`cc-surface group relative flex cursor-pointer flex-col overflow-hidden rounded-2xl transition-all duration-150 select-none hover:-translate-y-0.5 ${
                            isSelected
                              ? "border-blue-500 ring-2 ring-blue-500/25 dark:border-blue-400"
                              : "hover:border-blue-400/70 dark:hover:border-blue-400/50"
                          }`}
                        >
                          <div className={`relative flex h-36 items-center justify-center overflow-hidden ${bg}`}>
                            {isImage && (item.byte_count ?? 0) <= 25 * 1024 * 1024 ? (
                              <img
                                src={api.fileThumbUrl(item.id, 400)}
                                alt={item.name}
                                loading="lazy"
                                onError={(e) => {
                                  const img = e.currentTarget;
                                  if (!img.dataset.fallback) {
                                    img.dataset.fallback = "1";
                                    img.src = api.filePreviewUrl(item.id);
                                  }
                                }}
                                className="h-full w-full object-cover transition duration-300 group-hover:scale-105"
                              />
                            ) : (
                              <Icon className={`h-11 w-11 transition-transform duration-200 group-hover:scale-105 ${color}`} aria-hidden="true" />
                            )}
                            <span className="absolute top-2.5 left-2.5 rounded-md bg-slate-900/65 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-white backdrop-blur-md">
                              {badge}
                            </span>
                            <button
                              type="button"
                              aria-label={`Select ${item.name}`}
                              onClick={(e) => toggleSelect(item.id, e)}
                              className={`absolute top-2.5 right-2.5 flex h-6 w-6 cursor-pointer items-center justify-center rounded-lg border transition-all ${
                                isSelected
                                  ? "border-blue-600 bg-blue-600 text-white opacity-100"
                                  : "border-white/70 bg-slate-900/40 text-white opacity-0 backdrop-blur-md group-hover:opacity-100"
                              }`}
                            >
                              {isSelected ? <Check className="h-3.5 w-3.5" /> : null}
                            </button>
                          </div>
                          <div className="flex items-center justify-between gap-2 px-3.5 py-3">
                            <div className="min-w-0">
                              <p
                                title={item.name}
                                className="truncate text-sm font-semibold text-slate-900 dark:text-slate-100"
                              >
                                {item.name}
                              </p>
                              <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                                {formatBytes(item.byte_count)}
                              </p>
                            </div>
                            <button
                              type="button"
                              aria-label={`More actions for ${item.name}`}
                              onClick={(e) => handleMoreButtonClick(e, item)}
                              className="shrink-0 cursor-pointer rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/10 dark:hover:text-white"
                            >
                              <MoreVertical className="h-4 w-4" />
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}
            </div>
          ) : (
            <div className="cc-surface overflow-hidden rounded-2xl">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200/80 bg-slate-50/70 text-[11px] font-semibold tracking-wider text-slate-500 uppercase dark:border-white/[0.07] dark:bg-slate-950/50 dark:text-slate-400">
                    <tr>
                      <th className="w-10 px-4 py-3">
                        <button
                          type="button"
                          aria-label={allSelected ? "Unselect all" : "Select all"}
                          onClick={() => setSelectedIds(allSelected ? [] : allItems.map((i) => i.id))}
                          className="cursor-pointer text-slate-400 hover:text-blue-600"
                        >
                          {allSelected ? <CheckSquare className="h-4 w-4 text-blue-600" /> : <Square className="h-4 w-4" />}
                        </button>
                      </th>
                      <th className="px-4 py-3">Name</th>
                      <th className="px-4 py-3">Size</th>
                      <th className="px-4 py-3">Modified</th>
                      <th className="px-4 py-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
                    {allItems.map((item) => {
                      const canModify = user?.role === "admin" || item.effective_mask === "RW";
                      const { Icon, color } = getFileVisual(item.detected_mime, item.name);
                      const isSelected = selectedIds.includes(item.id);
                      const isDropOver = item.kind === "folder" && dropTargetFolderId === item.id;
                      return (
                        <tr
                          key={item.id}
                          draggable={canWriteHere}
                          onDragStart={(e) => handleDragStartNode(e, item)}
                          onDragOver={(e) => {
                            if (item.kind === "folder" && canWriteHere) {
                              e.preventDefault();
                              setDropTargetFolderId(item.id);
                            }
                          }}
                          onDragLeave={() => setDropTargetFolderId(null)}
                          onDrop={(e) => item.kind === "folder" && handleFolderDrop(e, item.id)}
                          onClick={() =>
                            item.kind === "folder" ? openFolder(item.id) : setPreviewTarget(item)
                          }
                          onContextMenu={(e) => handleItemContextMenu(e, item)}
                          className={`cursor-pointer transition-colors ${
                            isDropOver
                              ? "bg-blue-100/80 dark:bg-blue-500/25"
                              : isSelected
                                ? "bg-blue-50/70 dark:bg-blue-500/15"
                                : "hover:bg-blue-50/40 dark:hover:bg-white/[0.04]"
                          }`}
                        >
                          <td className="px-4 py-3" onClick={(e) => toggleSelect(item.id, e)}>
                            {isSelected ? (
                              <CheckSquare className="h-4 w-4 text-blue-600" />
                            ) : (
                              <Square className="h-4 w-4 text-slate-300 dark:text-slate-600" />
                            )}
                          </td>
                          <td className="px-4 py-3 font-medium text-slate-900 dark:text-slate-100">
                            <span className="inline-flex items-center gap-3">
                              {item.kind === "folder" ? (
                                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
                                  <Folder className="h-4 w-4" aria-hidden="true" />
                                </span>
                              ) : (
                                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-100 dark:bg-white/[0.06]">
                                  <Icon className={`h-4 w-4 ${color}`} aria-hidden="true" />
                                </span>
                              )}
                              <span className="truncate">{item.name}</span>
                            </span>
                          </td>
                          <td className="px-4 py-3 text-xs text-slate-500 dark:text-slate-400">
                            {item.kind === "file" ? formatBytes(item.byte_count) : "—"}
                          </td>
                          <td className="px-4 py-3 text-xs text-slate-500 dark:text-slate-400">
                            {formatDateTime(item.modified_at)}
                          </td>
                          <td className="px-4 py-3" onClick={(e) => e.stopPropagation()}>
                            <div className="flex justify-end gap-1">
                              {item.kind === "file" && (
                                <>
                                  <button
                                    type="button"
                                    aria-label={`Preview ${item.name}`}
                                    onClick={() => setPreviewTarget(item)}
                                    className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-blue-50 hover:text-blue-600 dark:text-slate-400 dark:hover:bg-blue-500/15 dark:hover:text-blue-300"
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
                                </>
                              )}
                              <button
                                type="button"
                                aria-label={`Share ${item.name}`}
                                onClick={() => setShareTarget(item)}
                                className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-blue-50 hover:text-blue-600 dark:text-slate-400 dark:hover:bg-blue-500/15 dark:hover:text-blue-300"
                              >
                                <Share2 className="h-4 w-4" />
                              </button>
                              {canModify && (
                                <>
                                  <button
                                    type="button"
                                    aria-label={`Rename ${item.name}`}
                                    onClick={() => startRename(item)}
                                    className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-white/10 dark:hover:text-white"
                                  >
                                    <Pencil className="h-4 w-4" />
                                  </button>
                                  <button
                                    type="button"
                                    aria-label={`Move ${item.name} to Trash`}
                                    onClick={() => startTrash(item)}
                                    className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-rose-50 hover:text-rose-600 dark:text-slate-400 dark:hover:bg-rose-500/15 dark:hover:text-rose-400"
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
            </div>
          )}
        </div>
      )}

      {contextMenu &&
        createPortal(
          <div
            role="menu"
            style={{ top: contextMenu.y, left: contextMenu.x }}
            onClick={(e) => e.stopPropagation()}
            className="cc-surface cc-animate-scale fixed z-50 w-56 overflow-hidden rounded-2xl p-1.5 text-sm shadow-2xl"
          >
            {contextMenu.target === null ? (
              <>
                {canWriteHere && (
                  <>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={openNewFolderModal}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
                    >
                      <FolderPlus className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                      <span>New folder</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={openNewFileModal}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-emerald-50 hover:text-emerald-700 dark:text-slate-200 dark:hover:bg-emerald-500/15 dark:hover:text-emerald-200"
                    >
                      <FilePlus className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                      <span>New file</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setContextMenu(null);
                        fileInputRef.current?.click();
                      }}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
                    >
                      <Upload className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                      <span>Upload files</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setContextMenu(null);
                        folderInputRef.current?.click();
                      }}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
                    >
                      <FolderUp className="h-4 w-4 text-sky-600 dark:text-sky-400" />
                      <span>Upload folder</span>
                    </button>
                    <div className="my-1 border-t border-slate-200/70 dark:border-white/[0.08]" />
                  </>
                )}
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setContextMenu(null);
                    void nodesQuery.refetch();
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.06]"
                >
                  <RefreshCw className="h-4 w-4 text-slate-400" />
                  <span>Refresh</span>
                </button>
              </>
            ) : contextMenu.target.kind === "folder" ? (
              <>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => contextMenu.target && openFolder(contextMenu.target.id)}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
                >
                  <FolderOpen className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                  <span>Open</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    const target = contextMenu.target;
                    setContextMenu(null);
                    if (target) void handleDownloadZip([target.id], `${target.name}.zip`);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-emerald-50 hover:text-emerald-700 dark:text-slate-200 dark:hover:bg-emerald-500/15 dark:hover:text-emerald-200"
                >
                  <Archive className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                  <span>Download ZIP</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    const target = contextMenu.target;
                    setContextMenu(null);
                    if (target) setShareTarget(target);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
                >
                  <Share2 className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                  <span>Share link</span>
                </button>
                {contextCanModify && (
                  <>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        const target = contextMenu.target;
                        setContextMenu(null);
                        if (target) setPickerState({ mode: "move", nodeIds: [target.id] });
                      }}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.06]"
                    >
                      <FolderInput className="h-4 w-4 text-slate-400" />
                      <span>Move to...</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        const target = contextMenu.target;
                        setContextMenu(null);
                        if (target) setPickerState({ mode: "copy", nodeIds: [target.id] });
                      }}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.06]"
                    >
                      <Copy className="h-4 w-4 text-slate-400" />
                      <span>Copy to...</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => contextMenu.target && startRename(contextMenu.target)}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.06]"
                    >
                      <Pencil className="h-4 w-4 text-slate-400" />
                      <span>Rename</span>
                    </button>
                    <div className="my-1 border-t border-slate-200/70 dark:border-white/[0.08]" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => contextMenu.target && startTrash(contextMenu.target)}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-rose-600 transition-colors hover:bg-rose-50 dark:text-rose-400 dark:hover:bg-rose-500/15"
                    >
                      <Trash2 className="h-4 w-4" />
                      <span>Move to Trash</span>
                    </button>
                  </>
                )}
              </>
            ) : (
              <>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    const target = contextMenu.target;
                    setContextMenu(null);
                    if (target) setPreviewTarget(target);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
                >
                  <Eye className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                  <span>View / Edit</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    const target = contextMenu.target;
                    setContextMenu(null);
                    if (target) void streamDownloadFile(target.id, target.name);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-emerald-50 hover:text-emerald-700 dark:text-slate-200 dark:hover:bg-emerald-500/15 dark:hover:text-emerald-200"
                >
                  <Download className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                  <span>Download</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    const target = contextMenu.target;
                    setContextMenu(null);
                    if (target) setShareTarget(target);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-blue-50 hover:text-blue-700 dark:text-slate-200 dark:hover:bg-blue-500/15 dark:hover:text-blue-200"
                >
                  <Share2 className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                  <span>Share link</span>
                </button>
                {contextCanModify && (
                  <>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        const target = contextMenu.target;
                        setContextMenu(null);
                        if (target) setPickerState({ mode: "move", nodeIds: [target.id] });
                      }}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.06]"
                    >
                      <FolderInput className="h-4 w-4 text-slate-400" />
                      <span>Move to...</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        const target = contextMenu.target;
                        setContextMenu(null);
                        if (target) setPickerState({ mode: "copy", nodeIds: [target.id] });
                      }}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.06]"
                    >
                      <Copy className="h-4 w-4 text-slate-400" />
                      <span>Copy to...</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => contextMenu.target && startRename(contextMenu.target)}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-slate-700 transition-colors hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.06]"
                    >
                      <Pencil className="h-4 w-4 text-slate-400" />
                      <span>Rename</span>
                    </button>
                    <div className="my-1 border-t border-slate-200/70 dark:border-white/[0.08]" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => contextMenu.target && startTrash(contextMenu.target)}
                      className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-left font-medium text-rose-600 transition-colors hover:bg-rose-50 dark:text-rose-400 dark:hover:bg-rose-500/15"
                    >
                      <Trash2 className="h-4 w-4" />
                      <span>Move to Trash</span>
                    </button>
                  </>
                )}
              </>
            )}
          </div>,
          document.body,
        )}

      <ModalDialog
        open={newFolderOpen}
        title="Create new folder"
        onClose={() => setNewFolderOpen(false)}
        maxWidthClass="max-w-md"
      >
        <form onSubmit={handleCreateFolderSubmit} className="space-y-4">
          <div>
            <label htmlFor="new-folder-name" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Folder name
            </label>
            <input
              id="new-folder-name"
              type="text"
              required
              autoFocus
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

      <ModalDialog
        open={newFileOpen}
        title="Create new file"
        onClose={() => setNewFileOpen(false)}
        maxWidthClass="max-w-lg"
      >
        <form onSubmit={handleCreateFileSubmit} className="space-y-4">
          <div>
            <label htmlFor="new-file-name" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              File name
            </label>
            <input
              id="new-file-name"
              type="text"
              required
              autoFocus
              maxLength={255}
              value={newFileName}
              onChange={(e) => setNewFileName(e.target.value)}
              className="cc-input"
              placeholder="notes.txt"
            />
          </div>
          <div>
            <label htmlFor="new-file-content" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Content (optional)
            </label>
            <textarea
              id="new-file-content"
              rows={6}
              value={newFileContent}
              onChange={(e) => setNewFileContent(e.target.value)}
              className="cc-input font-mono text-xs"
              placeholder="Type text content..."
            />
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setNewFileOpen(false)} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" className="cc-btn-primary">
              Create file
            </button>
          </div>
        </form>
      </ModalDialog>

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
            <label htmlFor="rename-input" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              New name
            </label>
            <input
              id="rename-input"
              type="text"
              required
              autoFocus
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

      <ModalDialog
        open={trashTargets.length > 0}
        title="Move to Trash"
        description={
          trashTargets.length === 1 && trashTargets[0]
            ? `Move "${trashTargets[0].name}" to Trash? You can restore it later from Trash.`
            : `Move ${trashTargets.length} selected items to Trash? You can restore them later from Trash.`
        }
        onClose={() => setTrashTargets([])}
        maxWidthClass="max-w-md"
      >
        <div className="flex justify-end gap-2">
          <button type="button" onClick={() => setTrashTargets([])} className="cc-btn-secondary">
            Cancel
          </button>
          <button
            type="button"
            disabled={trashMut.isPending}
            onClick={() => trashTargets.length > 0 && trashMut.mutate(trashTargets)}
            className="cc-btn-danger"
          >
            {trashMut.isPending ? "Moving..." : "Move to Trash"}
          </button>
        </div>
      </ModalDialog>

      {effectiveRoot && (
        <FolderPickerDialog
          open={Boolean(pickerState)}
          mode={pickerState?.mode ?? "move"}
          rootId={effectiveRoot.id}
          itemCount={pickerState?.nodeIds.length ?? 0}
          isBusy={moveCopyMut.isPending}
          onClose={() => setPickerState(null)}
          onConfirm={(destinationId) => {
            if (pickerState) {
              moveCopyMut.mutate({
                mode: pickerState.mode,
                nodeIds: pickerState.nodeIds,
                destinationId,
              });
            }
          }}
        />
      )}

      <ShareDialog node={shareTarget} onClose={() => setShareTarget(null)} />

      <PreviewModal
        node={previewTarget}
        siblings={fileItems}
        onSelectNode={(next) => setPreviewTarget(next)}
        onClose={() => setPreviewTarget(null)}
        canEdit={Boolean(previewTarget && (user?.role === "admin" || previewTarget.effective_mask === "RW"))}
        onShare={(n) => setShareTarget(n)}
        onRename={
          previewTarget && (user?.role === "admin" || previewTarget.effective_mask === "RW")
            ? startRename
            : undefined
        }
        onTrash={
          previewTarget && (user?.role === "admin" || previewTarget.effective_mask === "RW")
            ? startTrash
            : undefined
        }
      />
    </div>
  );
}
