import { AlertCircle, Inbox, Loader2, Sparkles } from "lucide-react";

export function LoadingState({ label = "Loading..." }: { label?: string }) {
  return (
    <div
      className="cc-surface flex flex-col items-center justify-center gap-3 rounded-2xl p-12 text-sm text-slate-600 dark:text-slate-400"
      role="status"
    >
      <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-indigo-50 text-indigo-600 dark:bg-indigo-500/15 dark:text-indigo-400">
        <Loader2 className="h-5 w-5 animate-spin" />
      </div>
      <span className="font-medium">{label}</span>
    </div>
  );
}

export function EmptyState({
  title,
  description,
}: {
  title: string;
  description?: string;
}) {
  return (
    <div className="cc-surface flex flex-col items-center justify-center rounded-2xl border-dashed px-6 py-14 text-center">
      <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
        <Inbox className="h-6 w-6" aria-hidden="true" />
      </div>
      <p className="text-sm font-semibold text-slate-900 dark:text-white">{title}</p>
      {description && (
        <p className="mt-1.5 max-w-md text-xs leading-relaxed text-slate-500 dark:text-slate-400">
          {description}
        </p>
      )}
    </div>
  );
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200/90 bg-rose-50/90 px-4 py-3 text-sm text-rose-800 backdrop-blur-sm dark:border-rose-500/30 dark:bg-rose-950/40 dark:text-rose-200"
    >
      <div className="flex items-center gap-2.5">
        <AlertCircle className="h-4 w-4 shrink-0 text-rose-600 dark:text-rose-400" aria-hidden="true" />
        <span className="font-medium">{message}</span>
      </div>
      {onRetry && (
        <button type="button" onClick={onRetry} className="cc-btn-secondary px-3 py-1.5 text-xs">
          Retry
        </button>
      )}
    </div>
  );
}

export function StaleNotice({ visible }: { visible: boolean }) {
  if (!visible) return null;
  return (
    <div
      role="status"
      className="flex items-center gap-2.5 rounded-xl border border-amber-300/80 bg-amber-50/90 px-4 py-2.5 text-xs font-medium text-amber-900 backdrop-blur-sm dark:border-amber-500/30 dark:bg-amber-950/40 dark:text-amber-200"
    >
      <Sparkles className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden="true" />
      <span>Connection degraded — displayed data may be stale until the next successful heartbeat.</span>
    </div>
  );
}
