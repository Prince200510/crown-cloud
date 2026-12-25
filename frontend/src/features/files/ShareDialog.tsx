import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, Lock } from "lucide-react";
import { ApiError, api } from "../../api/client";
import type { NodeSummary, ShareLinkItem } from "../../api/types";
import { formatDateTime } from "../../app/format";
import { ModalDialog } from "../../components/ModalDialog";
import { ErrorBanner } from "../../components/StateViews";

export function ShareDialog({
  node,
  onClose,
}: {
  node: NodeSummary | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [expiresHours, setExpiresHours] = useState<number>(24);
  const [password, setPassword] = useState("");
  const [created, setCreated] = useState<ShareLinkItem | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const createMut = useMutation({
    mutationFn: () =>
      api.createShare({
        node_id: node!.id,
        expires_hours: expiresHours,
        password: password.trim() || null,
      }),
    onSuccess: (res) => {
      setCreated(res);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["shares"] });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.detail : "Failed to create share link.");
    },
  });

  const handleClose = () => {
    setCreated(null);
    setPassword("");
    setError(null);
    setCopied(false);
    onClose();
  };

  const handleCopy = async () => {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.url);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!node) return;
    createMut.mutate();
  };

  return (
    <ModalDialog
      open={Boolean(node)}
      title={node ? `Share "${node.name}"` : "Create share link"}
      description="Generate an expiring public link anyone can open without a CrownCloud account."
      onClose={handleClose}
      maxWidthClass="max-w-md"
    >
      {created ? (
        <div className="space-y-4">
          <div className="cc-surface-subtle rounded-xl p-3.5">
            <p className="text-xs font-semibold text-slate-600 dark:text-slate-300">Shareable URL</p>
            <p className="mt-1.5 break-all font-mono text-xs text-blue-600 dark:text-blue-400">{created.url}</p>
            <p className="mt-2 text-[11px] text-slate-500 dark:text-slate-400">
              Expires {formatDateTime(created.expires_at)}
              {created.has_password ? " · Password protected" : ""}
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <button type="button" onClick={handleClose} className="cc-btn-secondary">
              Done
            </button>
            <button type="button" onClick={() => void handleCopy()} className="cc-btn-primary">
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
              <span>{copied ? "Copied!" : "Copy Link"}</span>
            </button>
          </div>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          {error && <ErrorBanner message={error} />}
          <div>
            <label htmlFor="share-expiry" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Link expiration
            </label>
            <select
              id="share-expiry"
              value={expiresHours}
              onChange={(e) => setExpiresHours(Number(e.target.value))}
              className="cc-input cursor-pointer"
            >
              <option value={1}>1 hour</option>
              <option value={24}>24 hours</option>
              <option value={168}>7 days</option>
              <option value={720}>30 days</option>
            </select>
          </div>
          <div>
            <label htmlFor="share-pw" className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-slate-700 dark:text-slate-300">
              <Lock className="h-3.5 w-3.5 text-slate-400" />
              <span>Optional password</span>
            </label>
            <input
              id="share-pw"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="cc-input"
              placeholder="Leave blank for open link"
            />
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <button type="button" onClick={handleClose} className="cc-btn-secondary">
              Cancel
            </button>
            <button type="submit" disabled={createMut.isPending} className="cc-btn-primary">
              <Link2 className="h-4 w-4" />
              <span>{createMut.isPending ? "Creating..." : "Create Share Link"}</span>
            </button>
          </div>
        </form>
      )}
    </ModalDialog>
  );
}
