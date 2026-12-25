/**
 * Sequential chunked XHR upload runner (with progress, cancellation, and resume from durable_offset)
 * and streaming file download helper (File System Access API pipeTo with native download fallback —
 * NEVER buffers large files into an in-memory Blob).
 */
import { API_BASE_URL, ApiError, api, getCsrfToken } from "./client";
import { sha256Hex } from "./sha256";
import type { UploadPartAckResponse, UploadStatusResponse } from "./types";

export interface UploadProgressSnapshot {
  uploadId: string | null;
  uploadedBytes: number;
  totalBytes: number;
  phase:
    | "queued"
    | "uploading"
    | "finalizing"
    | "completed"
    | "quarantined"
    | "failed"
    | "cancelled";
  reservedName?: string;
  errorMessage?: string;
}

export interface UploadController {
  cancel: () => void;
}

function sendChunkXhr(params: {
  uploadId: string;
  offset: number;
  chunk: ArrayBuffer;
  partSha256: string;
  onProgress: (loadedBytes: number) => void;
  onXhrCreated: (xhr: XMLHttpRequest) => void;
}): Promise<UploadPartAckResponse> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    params.onXhrCreated(xhr);
    xhr.open("PUT", `${API_BASE_URL}/uploads/${encodeURIComponent(params.uploadId)}/parts/${params.offset}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("X-Part-SHA256", params.partSha256);
    const csrf = getCsrfToken();
    if (csrf) {
      xhr.setRequestHeader("X-CSRF-Token", csrf);
    }

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable) {
        params.onProgress(ev.loaded);
      }
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as UploadPartAckResponse);
        } catch {
          reject(new ApiError({ status: xhr.status, code: "invalid_response", detail: "Malformed upload response." }));
        }
        return;
      }
      try {
        const problem = JSON.parse(xhr.responseText) as { code?: string; detail?: string; status?: number };
        reject(
          new ApiError({
            status: problem.status ?? xhr.status,
            code: problem.code ?? "upload_error",
            detail: problem.detail ?? "Chunk upload failed.",
          }),
        );
      } catch {
        reject(new ApiError({ status: xhr.status, code: "upload_error", detail: "Chunk upload failed." }));
      }
    };

    xhr.onerror = () => {
      reject(new ApiError({ status: 0, code: "network_error", detail: "Network error during chunk upload." }));
    };
    xhr.onabort = () => {
      reject(new ApiError({ status: 0, code: "aborted", detail: "Upload cancelled." }));
    };

    xhr.send(params.chunk);
  });
}

export function startChunkedUpload(params: {
  file: File;
  parentId: string;
  existingUploadId?: string | null;
  idempotencyKey: string;
  onUpdate: (snap: UploadProgressSnapshot) => void;
  onFinished: (finalStatus: UploadStatusResponse | null, error?: ApiError) => void;
}): UploadController {
  let cancelled = false;
  let activeXhr: XMLHttpRequest | null = null;
  let uploadId: string | null = params.existingUploadId ?? null;

  const cancel = () => {
    cancelled = true;
    if (activeXhr) {
      activeXhr.abort();
      activeXhr = null;
    }
    if (uploadId) {
      void api.cancelUpload(uploadId).catch(() => undefined);
    }
    params.onUpdate({
      uploadId,
      uploadedBytes: 0,
      totalBytes: params.file.size,
      phase: "cancelled",
      errorMessage: "Upload cancelled.",
    });
  };

  void (async () => {
    try {
      let reservation: UploadStatusResponse;
      if (uploadId) {
        // Resume existing reservation from server durable_offset
        reservation = await api.getUploadStatus(uploadId);
      } else {
        reservation = await api.createUpload(
          {
            parent_id: params.parentId,
            name: params.file.name,
            declared_size: params.file.size,
            declared_mime: params.file.type || null,
          },
          params.idempotencyKey,
        );
        uploadId = reservation.id;
      }

      if (cancelled) return;

      const chunkSize = reservation.chunk_size;
      let offset = reservation.durable_offset;

      params.onUpdate({
        uploadId,
        uploadedBytes: offset,
        totalBytes: params.file.size,
        phase: "uploading",
        reservedName: reservation.reserved_name,
      });

      // Stream sequential raw chunks (0-byte files skip straight to /complete)
      while (offset < params.file.size) {
        if (cancelled) return;
        const end = Math.min(offset + chunkSize, params.file.size);
        const blobSlice = params.file.slice(offset, end);
        const arrayBuf = await blobSlice.arrayBuffer();
        const partSha = await sha256Hex(arrayBuf);
        if (cancelled) return;

        const baseOffset = offset;
        const ack = await sendChunkXhr({
          uploadId,
          offset: baseOffset,
          chunk: arrayBuf,
          partSha256: partSha,
          onProgress: (loaded) => {
            if (!cancelled) {
              params.onUpdate({
                uploadId,
                uploadedBytes: Math.min(params.file.size, baseOffset + loaded),
                totalBytes: params.file.size,
                phase: "uploading",
                reservedName: reservation.reserved_name,
              });
            }
          },
          onXhrCreated: (xhr) => {
            activeXhr = xhr;
          },
        });
        activeXhr = null;
        offset = ack.durable_offset;
        params.onUpdate({
          uploadId,
          uploadedBytes: offset,
          totalBytes: params.file.size,
          phase: "uploading",
          reservedName: reservation.reserved_name,
        });
      }

      if (cancelled) return;

      params.onUpdate({
        uploadId,
        uploadedBytes: params.file.size,
        totalBytes: params.file.size,
        phase: "finalizing",
        reservedName: reservation.reserved_name,
      });

      await api.completeUpload(uploadId);

      // Poll durable server job until terminal commit/quarantine/failure (never optimistic success!)
      for (let attempt = 0; attempt < 120; attempt += 1) {
        if (cancelled) return;
        const st = await api.getUploadStatus(uploadId);
        if (st.status === "completed") {
          params.onUpdate({
            uploadId,
            uploadedBytes: params.file.size,
            totalBytes: params.file.size,
            phase: "completed",
            reservedName: st.reserved_name,
          });
          params.onFinished(st);
          return;
        }
        if (st.status === "quarantined") {
          const err = new ApiError({
            status: 422,
            code: st.failure_code ?? "quarantined",
            detail: `File quarantined during verification (${st.failure_code ?? "scanner_rejected"}).`,
          });
          params.onUpdate({
            uploadId,
            uploadedBytes: offset,
            totalBytes: params.file.size,
            phase: "quarantined",
            reservedName: st.reserved_name,
            errorMessage: err.detail,
          });
          params.onFinished(st, err);
          return;
        }
        if (st.status === "failed" || st.status === "expired" || st.status === "cancelled" || st.status === "needs_review") {
          const err = new ApiError({
            status: 409,
            code: st.failure_code ?? st.status,
            detail: `Upload ended with status: ${st.status}${st.failure_code ? ` (${st.failure_code})` : ""}.`,
          });
          params.onUpdate({
            uploadId,
            uploadedBytes: offset,
            totalBytes: params.file.size,
            phase: "failed",
            reservedName: st.reserved_name,
            errorMessage: err.detail,
          });
          params.onFinished(st, err);
          return;
        }
        await new Promise((r) => setTimeout(r, 300));
      }

      throw new ApiError({ status: 504, code: "finalize_timeout", detail: "Finalization is still running; check status shortly." });
    } catch (err) {
      if (cancelled) return;
      const apiErr =
        err instanceof ApiError
          ? err
          : new ApiError({ status: 0, code: "upload_error", detail: err instanceof Error ? err.message : "Upload failed." });
      params.onUpdate({
        uploadId,
        uploadedBytes: 0,
        totalBytes: params.file.size,
        phase: "failed",
        errorMessage: apiErr.detail,
      });
      params.onFinished(null, apiErr);
    }
  })();

  return { cancel };
}

interface SaveFilePickerWindow extends Window {
  showSaveFilePicker?: (opts: { suggestedName: string }) => Promise<{
    createWritable: () => Promise<WritableStream<Uint8Array>>;
  }>;
}

/**
 * Stream download directly to disk via File System Access API where supported,
 * otherwise trigger native browser download progress without buffering into a Blob.
 */
export async function streamDownloadFile(fileId: string, filename: string): Promise<void> {
  const url = api.fileContentUrl(fileId);
  const pickerWin = window as SaveFilePickerWindow;

  if (typeof pickerWin.showSaveFilePicker === "function") {
    try {
      const handle = await pickerWin.showSaveFilePicker({ suggestedName: filename });
      const resp = await fetch(url, { credentials: "include" });
      if (!resp.ok || !resp.body) {
        throw new Error(`Download failed (${resp.status})`);
      }
      const writable = await handle.createWritable();
      await resp.body.pipeTo(writable);
      return;
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return; // User closed file picker intentionally
      }
      // Fall through to native browser download
    }
  }

  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener noreferrer";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}
