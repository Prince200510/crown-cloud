import { Download, ShieldAlert } from "lucide-react";
import { api } from "../../api/client";
import { streamDownloadFile } from "../../api/transfers";
import type { NodeSummary } from "../../api/types";
import { formatBytes } from "../../app/format";
import { ModalDialog } from "../../components/ModalDialog";

const SAFE_IMAGES = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);
const SAFE_VIDEO = new Set(["video/mp4", "video/webm"]);
const SAFE_AUDIO = new Set(["audio/mpeg", "audio/ogg", "audio/wav"]);
const MAX_IMAGE_BYTES = 25 * 1024 * 1024;

export function PreviewModal({
  node,
  onClose,
}: {
  node: NodeSummary | null;
  onClose: () => void;
}) {
  if (!node) return null;
  const mime = (node.detected_mime ?? "application/octet-stream").toLowerCase();
  const previewUrl = api.filePreviewUrl(node.id);
  const size = node.byte_count ?? 0;

  const isSafeImage = SAFE_IMAGES.has(mime) && size <= MAX_IMAGE_BYTES;
  const isPdf = mime === "application/pdf";
  const isVideo = SAFE_VIDEO.has(mime);
  const isAudio = SAFE_AUDIO.has(mime);

  return (
    <ModalDialog
      open={Boolean(node)}
      title={node.name}
      description={`${mime} · ${formatBytes(node.byte_count)}`}
      onClose={onClose}
      maxWidthClass="max-w-3xl"
    >
      <div className="space-y-4">
        {isSafeImage && (
          <div className="flex max-h-[65vh] items-center justify-center overflow-auto rounded-md border border-slate-200 bg-slate-100 p-2 dark:border-slate-800 dark:bg-slate-950">
            <img src={previewUrl} alt={node.name} className="max-h-[60vh] max-w-full object-contain" />
          </div>
        )}

        {isPdf && (
          <div className="h-[65vh] overflow-hidden rounded-md border border-slate-200 dark:border-slate-800">
            {/* Local origin only + strict sandbox disabling active scripting */}
            <iframe
              src={previewUrl}
              title={`Preview of ${node.name}`}
              sandbox=""
              className="h-full w-full bg-white"
            />
          </div>
        )}

        {isVideo && (
          <video controls crossOrigin="use-credentials" className="max-h-[65vh] w-full rounded-md bg-black">
            <source src={previewUrl} type={mime} />
          </video>
        )}

        {isAudio && (
          <audio controls crossOrigin="use-credentials" className="w-full">
            <source src={previewUrl} type={mime} />
          </audio>
        )}

        {!isSafeImage && !isPdf && !isVideo && !isAudio && (
          <div className="flex items-start gap-3 rounded-md border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" aria-hidden="true" />
            <div>
              <p className="font-medium text-slate-900 dark:text-slate-100">Inline preview disabled for safety</p>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                Active, unrecognized, or oversized content ({mime}) is never rendered inline. Download the file directly to inspect it safely.
              </p>
            </div>
          </div>
        )}

        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className="cc-btn-secondary">
            Close
          </button>
          <button
            type="button"
            onClick={() => void streamDownloadFile(node.id, node.name)}
            className="cc-btn-primary"
          >
            <Download className="h-4 w-4" aria-hidden="true" />
            <span>Download</span>
          </button>
        </div>
      </div>
    </ModalDialog>
  );
}
