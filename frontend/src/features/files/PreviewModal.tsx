import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Code2,
  Download,
  Pause,
  Pencil,
  Play,
  RotateCcw,
  Save,
  Share2,
  ShieldAlert,
  Trash2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { ApiError, api } from "../../api/client";
import { streamDownloadFile } from "../../api/transfers";
import type { NodeSummary } from "../../api/types";
import { formatBytes } from "../../app/format";
import { ModalDialog } from "../../components/ModalDialog";
import { ErrorBanner } from "../../components/StateViews";

const SAFE_IMAGES = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);
const SAFE_VIDEO = new Set(["video/mp4", "video/webm"]);
const SAFE_AUDIO = new Set(["audio/mpeg", "audio/ogg", "audio/wav"]);
const TEXT_EXTS = new Set([
  "txt",
  "md",
  "json",
  "csv",
  "js",
  "ts",
  "tsx",
  "jsx",
  "py",
  "html",
  "css",
  "xml",
  "yml",
  "yaml",
  "ps1",
  "sh",
  "sql",
  "log",
  "ini",
  "toml",
  "env",
  "cfg",
  "java",
  "c",
  "cpp",
  "h",
]);
const MAX_IMAGE_BYTES = 25 * 1024 * 1024;
const MAX_TEXT_BYTES = 2 * 1024 * 1024;

function isEditableTextNode(node: NodeSummary | null): boolean {
  if (!node || node.kind !== "file") return false;
  if ((node.byte_count ?? 0) > MAX_TEXT_BYTES) return false;
  const mime = (node.detected_mime ?? "").toLowerCase();
  if (mime.startsWith("text/") || mime === "application/json" || mime === "application/xml") return true;
  const ext = node.name.includes(".") ? node.name.split(".").pop()?.toLowerCase() ?? "" : "";
  return TEXT_EXTS.has(ext);
}

export function PreviewModal({
  node,
  siblings,
  onSelectNode,
  onClose,
  onRename,
  onTrash,
  onShare,
  canEdit,
}: {
  node: NodeSummary | null;
  siblings?: NodeSummary[];
  onSelectNode?: (next: NodeSummary) => void;
  onClose: () => void;
  onRename?: (node: NodeSummary) => void;
  onTrash?: (node: NodeSummary) => void;
  onShare?: (node: NodeSummary) => void;
  canEdit?: boolean;
}) {
  const queryClient = useQueryClient();
  const [textContent, setTextContent] = useState<string | null>(null);
  const [textError, setTextError] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [slideshow, setSlideshow] = useState(false);
  const touchStartX = useRef<number | null>(null);

  const fileSiblings = (siblings ?? []).filter((s) => s.kind === "file");
  const currentIdx = node ? fileSiblings.findIndex((s) => s.id === node.id) : -1;
  const hasPrev = currentIdx > 0 && Boolean(onSelectNode);
  const hasNext = currentIdx >= 0 && currentIdx < fileSiblings.length - 1 && Boolean(onSelectNode);

  const mime = (node?.detected_mime ?? "application/octet-stream").toLowerCase();
  const size = node?.byte_count ?? 0;
  const isSafeText = isEditableTextNode(node);
  const isSafeImage = Boolean(node) && SAFE_IMAGES.has(mime) && size <= MAX_IMAGE_BYTES;
  const isPdf = Boolean(node) && mime === "application/pdf";
  const isVideo = Boolean(node) && SAFE_VIDEO.has(mime);
  const isAudio = Boolean(node) && SAFE_AUDIO.has(mime);
  const previewUrl = node ? api.filePreviewUrl(node.id) : "";

  const goPrev = () => {
    if (hasPrev && onSelectNode) {
      const target = fileSiblings[currentIdx - 1];
      if (target) onSelectNode(target);
    }
  };

  const goNext = () => {
    if (hasNext && onSelectNode) {
      const target = fileSiblings[currentIdx + 1];
      if (target) onSelectNode(target);
    }
  };

  useEffect(() => {
    setZoom(1);
    setEditing(false);
    setSaveError(null);
    setSavedNotice(false);
    if (!node || !isSafeText) {
      setTextContent(null);
      setTextError(false);
      return;
    }
    let cancelled = false;
    setTextContent(null);
    setTextError(false);
    fetch(api.fileContentUrl(node.id), { credentials: "include" })
      .then((res) => {
        if (!res.ok) throw new Error("Failed");
        return res.text();
      })
      .then((txt) => {
        if (!cancelled) {
          setTextContent(txt);
          setDraft(txt);
        }
      })
      .catch(() => {
        if (!cancelled) setTextError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [node?.id, isSafeText]);

  useEffect(() => {
    if (!node) {
      setSlideshow(false);
      return;
    }
    if (!slideshow || !isSafeImage || !hasNext) return;
    const timer = window.setInterval(() => {
      goNext();
    }, 4000);
    return () => window.clearInterval(timer);
  }, [slideshow, node?.id, isSafeImage, hasNext, currentIdx]);

  useEffect(() => {
    if (!node || editing) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowLeft" && hasPrev) {
        e.preventDefault();
        goPrev();
      } else if (e.key === "ArrowRight" && hasNext) {
        e.preventDefault();
        goNext();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [node?.id, editing, hasPrev, hasNext, currentIdx]);

  const saveMut = useMutation({
    mutationFn: () => api.saveFileText(node!.id, draft),
    onSuccess: () => {
      setTextContent(draft);
      setEditing(false);
      setSaveError(null);
      setSavedNotice(true);
      setTimeout(() => setSavedNotice(false), 2500);
      void queryClient.invalidateQueries({ queryKey: ["nodes"] });
      void queryClient.invalidateQueries({ queryKey: ["recent"] });
    },
    onError: (err) => {
      setSaveError(err instanceof ApiError ? err.detail : "Failed to save file.");
    },
  });

  if (!node) return null;

  const hasPreview = isSafeImage || isPdf || isVideo || isAudio || isSafeText;
  const counterLabel =
    currentIdx >= 0 && fileSiblings.length > 1 ? ` · ${currentIdx + 1} / ${fileSiblings.length}` : "";

  return (
    <ModalDialog
      open={Boolean(node)}
      title={node.name}
      description={`${mime} · ${formatBytes(node.byte_count)}${counterLabel}`}
      onClose={onClose}
      maxWidthClass="max-w-5xl"
    >
      <div
        className="space-y-4"
        onTouchStart={(e) => {
          touchStartX.current = e.touches[0]?.clientX ?? null;
        }}
        onTouchEnd={(e) => {
          if (touchStartX.current === null || editing) return;
          const endX = e.changedTouches[0]?.clientX ?? touchStartX.current;
          const delta = endX - touchStartX.current;
          touchStartX.current = null;
          if (delta > 55 && hasPrev) goPrev();
          if (delta < -55 && hasNext) goNext();
        }}
      >
        {isSafeImage && (
          <div className="space-y-2.5">
            <div className="relative flex max-h-[65vh] min-h-[260px] items-center justify-center overflow-auto rounded-2xl border border-slate-200/80 bg-slate-950 p-3 dark:border-white/10">
              {hasPrev && (
                <button
                  type="button"
                  onClick={goPrev}
                  aria-label="Previous file"
                  className="absolute left-3 z-10 flex h-10 w-10 cursor-pointer items-center justify-center rounded-full bg-slate-900/75 text-white backdrop-blur-md transition-colors hover:bg-blue-600"
                >
                  <ChevronLeft className="h-5 w-5" />
                </button>
              )}
              <img
                src={previewUrl}
                alt={node.name}
                style={{ transform: `scale(${zoom})`, transition: "transform 180ms ease" }}
                className="max-h-[60vh] max-w-full rounded-lg object-contain"
              />
              {hasNext && (
                <button
                  type="button"
                  onClick={goNext}
                  aria-label="Next file"
                  className="absolute right-3 z-10 flex h-10 w-10 cursor-pointer items-center justify-center rounded-full bg-slate-900/75 text-white backdrop-blur-md transition-colors hover:bg-blue-600"
                >
                  <ChevronRight className="h-5 w-5" />
                </button>
              )}
            </div>
            <div className="flex flex-wrap items-center justify-center gap-1.5">
              <button
                type="button"
                onClick={() => setZoom((z) => Math.max(0.5, Math.round((z - 0.25) * 100) / 100))}
                className="cc-btn-secondary h-8 px-2.5 text-xs"
              >
                <ZoomOut className="h-3.5 w-3.5" />
              </button>
              <span className="min-w-[3.2rem] text-center font-mono text-xs text-slate-600 dark:text-slate-300">
                {Math.round(zoom * 100)}%
              </span>
              <button
                type="button"
                onClick={() => setZoom((z) => Math.min(3, Math.round((z + 0.25) * 100) / 100))}
                className="cc-btn-secondary h-8 px-2.5 text-xs"
              >
                <ZoomIn className="h-3.5 w-3.5" />
              </button>
              <button type="button" onClick={() => setZoom(1)} className="cc-btn-secondary h-8 px-2.5 text-xs">
                <RotateCcw className="h-3.5 w-3.5" />
              </button>
              {fileSiblings.length > 1 && (
                <button
                  type="button"
                  onClick={() => setSlideshow((s) => !s)}
                  className="cc-btn-secondary h-8 px-3 text-xs"
                >
                  {slideshow ? <Pause className="h-3.5 w-3.5 text-amber-600" /> : <Play className="h-3.5 w-3.5 text-blue-600" />}
                  <span>{slideshow ? "Stop Slideshow" : "Slideshow"}</span>
                </button>
              )}
            </div>
          </div>
        )}

        {isPdf && (
          <div className="h-[65vh] overflow-hidden rounded-2xl border border-slate-200/80 dark:border-white/10">
            <iframe
              src={previewUrl}
              title={`Preview of ${node.name}`}
              sandbox=""
              className="h-full w-full bg-white"
            />
          </div>
        )}

        {isVideo && (
          <div className="relative">
            <video key={node.id} controls crossOrigin="use-credentials" className="max-h-[65vh] w-full rounded-2xl bg-black">
              <source src={previewUrl} type={mime} />
            </video>
          </div>
        )}

        {isAudio && (
          <div className="cc-surface-subtle rounded-2xl p-6">
            <audio key={node.id} controls crossOrigin="use-credentials" className="w-full">
              <source src={previewUrl} type={mime} />
            </audio>
          </div>
        )}

        {isSafeText && (
          <div className="space-y-2.5">
            {saveError && <ErrorBanner message={saveError} />}
            {savedNotice && (
              <div className="flex items-center gap-2 rounded-xl bg-emerald-500/15 px-3.5 py-2 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
                <Check className="h-4 w-4" />
                <span>Saved to drive</span>
              </div>
            )}
            {editing ? (
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
                    e.preventDefault();
                    saveMut.mutate();
                  }
                }}
                rows={18}
                spellCheck={false}
                className="w-full rounded-2xl border border-blue-500/40 bg-slate-950 p-4 font-mono text-xs leading-relaxed text-slate-100 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/30 focus:outline-none"
              />
            ) : (
              <div className="max-h-[60vh] overflow-auto rounded-2xl border border-slate-200/80 bg-slate-950 p-5 font-mono text-xs leading-relaxed whitespace-pre-wrap text-slate-100 dark:border-white/10">
                {textError
                  ? "Could not load text preview. Use Download to inspect this file."
                  : textContent === null
                    ? "Loading file..."
                    : textContent || "(Empty file)"}
              </div>
            )}
          </div>
        )}

        {!hasPreview && (
          <div className="cc-surface-subtle flex items-start gap-3.5 rounded-2xl p-5 text-sm">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-500/15 dark:text-amber-400">
              <ShieldAlert className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <p className="font-semibold text-slate-900 dark:text-white">Inline preview unavailable</p>
              <p className="mt-1 text-xs leading-relaxed text-slate-500 dark:text-slate-400">
                This file type ({mime}) cannot be previewed inline. Download it directly to open locally.
              </p>
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-slate-200/75 pt-4 dark:border-white/[0.08]">
          <div className="flex flex-wrap items-center gap-2">
            {isSafeText && canEdit && !editing && textContent !== null && (
              <button
                type="button"
                onClick={() => {
                  setDraft(textContent);
                  setEditing(true);
                }}
                className="cc-btn-secondary"
              >
                <Code2 className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                <span>Edit File</span>
              </button>
            )}
            {editing && (
              <>
                <button
                  type="button"
                  disabled={saveMut.isPending}
                  onClick={() => saveMut.mutate()}
                  className="cc-btn-primary"
                >
                  <Save className="h-4 w-4" />
                  <span>{saveMut.isPending ? "Saving..." : "Save (Ctrl+S)"}</span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false);
                    setDraft(textContent ?? "");
                  }}
                  className="cc-btn-secondary"
                >
                  Cancel Edit
                </button>
              </>
            )}
            {onShare && (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  onShare(node);
                }}
                className="cc-btn-secondary"
              >
                <Share2 className="h-4 w-4 text-blue-600 dark:text-blue-400" />
                <span>Share</span>
              </button>
            )}
            {onRename && (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  onRename(node);
                }}
                className="cc-btn-secondary"
              >
                <Pencil className="h-4 w-4" />
                <span>Rename</span>
              </button>
            )}
            {onTrash && (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  onTrash(node);
                }}
                className="cc-btn-secondary text-rose-600 hover:border-rose-300 hover:bg-rose-50 dark:text-rose-400 dark:hover:border-rose-500/40 dark:hover:bg-rose-950/40"
              >
                <Trash2 className="h-4 w-4" />
                <span>Delete</span>
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            {!isSafeImage && hasPrev && (
              <button type="button" onClick={goPrev} className="cc-btn-secondary px-2.5" aria-label="Previous file">
                <ChevronLeft className="h-4 w-4" />
              </button>
            )}
            {!isSafeImage && hasNext && (
              <button type="button" onClick={goNext} className="cc-btn-secondary px-2.5" aria-label="Next file">
                <ChevronRight className="h-4 w-4" />
              </button>
            )}
            <button type="button" onClick={onClose} className="cc-btn-secondary">
              Close
            </button>
            <button
              type="button"
              onClick={() => void streamDownloadFile(node.id, node.name)}
              className="cc-btn-primary"
            >
              <Download className="h-4 w-4" />
              <span>Download</span>
            </button>
          </div>
        </div>
      </div>
    </ModalDialog>
  );
}
