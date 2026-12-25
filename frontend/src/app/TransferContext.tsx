import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { startChunkedUpload, type UploadController, type UploadProgressSnapshot } from "../api/transfers";
import { useAuth } from "./AuthContext";

export interface TransferItem {
  localId: string;
  file: File;
  parentId: string;
  idempotencyKey: string;
  uploadId: string | null;
  displayName: string;
  uploadedBytes: number;
  totalBytes: number;
  phase: UploadProgressSnapshot["phase"];
  errorMessage?: string;
}

interface TransferContextValue {
  items: TransferItem[];
  enqueueFiles: (parentId: string, files: File[]) => void;
  cancelTransfer: (localId: string) => void;
  retryTransfer: (localId: string) => void;
  clearFinished: () => void;
}

const TransferContext = createContext<TransferContextValue | null>(null);

function randomId(): string {
  if (typeof globalThis.crypto !== "undefined" && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`;
}

export function TransferProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const [items, setItems] = useState<TransferItem[]>([]);
  const controllersRef = useRef<Map<string, UploadController>>(new Map());

  // Abort and clear transfer queue on logout / user switch
  useEffect(() => {
    if (!user) {
      for (const ctrl of controllersRef.current.values()) {
        ctrl.cancel();
      }
      controllersRef.current.clear();
      setItems([]);
    }
  }, [user]);

  const launchUpload = useCallback(
    (entry: TransferItem) => {
      const ctrl = startChunkedUpload({
        file: entry.file,
        parentId: entry.parentId,
        existingUploadId: entry.uploadId,
        idempotencyKey: entry.idempotencyKey,
        onUpdate: (snap) => {
          setItems((prev) =>
            prev.map((it) =>
              it.localId === entry.localId
                ? {
                    ...it,
                    uploadId: snap.uploadId,
                    displayName: snap.reservedName ?? it.displayName,
                    uploadedBytes: snap.uploadedBytes,
                    totalBytes: snap.totalBytes,
                    phase: snap.phase,
                    errorMessage: snap.errorMessage,
                  }
                : it,
            ),
          );
        },
        onFinished: (finalStatus) => {
          controllersRef.current.delete(entry.localId);
          // Only refresh queries after server commit (never optimistic)
          if (finalStatus?.status === "completed") {
            void queryClient.invalidateQueries({ queryKey: ["nodes"] });
            void queryClient.invalidateQueries({ queryKey: ["recent"] });
            void queryClient.invalidateQueries({ queryKey: ["dashboard"] });
            void queryClient.invalidateQueries({ queryKey: ["storage"] });
          }
        },
      });
      controllersRef.current.set(entry.localId, ctrl);
    },
    [queryClient],
  );

  const enqueueFiles = useCallback(
    (parentId: string, files: File[]) => {
      const created: TransferItem[] = files.map((file) => ({
        localId: randomId(),
        file,
        parentId,
        idempotencyKey: randomId(),
        uploadId: null,
        displayName: file.name,
        uploadedBytes: 0,
        totalBytes: file.size,
        phase: "queued",
      }));
      setItems((prev) => [...created, ...prev]);
      for (const entry of created) {
        launchUpload(entry);
      }
    },
    [launchUpload],
  );

  const cancelTransfer = useCallback((localId: string) => {
    const ctrl = controllersRef.current.get(localId);
    if (ctrl) {
      ctrl.cancel();
      controllersRef.current.delete(localId);
    } else {
      setItems((prev) =>
        prev.map((it) => (it.localId === localId ? { ...it, phase: "cancelled", errorMessage: "Upload cancelled." } : it)),
      );
    }
  }, []);

  const retryTransfer = useCallback(
    (localId: string) => {
      setItems((prev) => {
        const target = prev.find((it) => it.localId === localId);
        if (!target) return prev;
        const freshKey = target.uploadId ? target.idempotencyKey : randomId();
        const updated: TransferItem = {
          ...target,
          idempotencyKey: freshKey,
          phase: "queued",
          errorMessage: undefined,
        };
        queueMicrotask(() => launchUpload(updated));
        return prev.map((it) => (it.localId === localId ? updated : it));
      });
    },
    [launchUpload],
  );

  const clearFinished = useCallback(() => {
    setItems((prev) => prev.filter((it) => it.phase === "queued" || it.phase === "uploading" || it.phase === "finalizing"));
  }, []);

  const value = useMemo<TransferContextValue>(
    () => ({ items, enqueueFiles, cancelTransfer, retryTransfer, clearFinished }),
    [items, enqueueFiles, cancelTransfer, retryTransfer, clearFinished],
  );

  return <TransferContext.Provider value={value}>{children}</TransferContext.Provider>;
}

export function useTransfers(): TransferContextValue {
  const ctx = useContext(TransferContext);
  if (!ctx) throw new Error("useTransfers must be used inside TransferProvider");
  return ctx;
}
