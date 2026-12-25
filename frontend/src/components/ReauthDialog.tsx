import { useState, type FormEvent } from "react";
import { ApiError, api } from "../api/client";
import { useAuth } from "../app/AuthContext";
import { ModalDialog } from "./ModalDialog";
import { ErrorBanner } from "./StateViews";

export function ReauthDialog() {
  const { user, reauthOpen, resolveReauth, setAuthenticated } = useAuth();
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleClose = () => {
    setPassword("");
    setTotpCode("");
    setError(null);
    resolveReauth(false);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const resp = await api.reauth({
        password,
        totp_code: user?.totp_enabled ? totpCode.trim() : null,
      });
      setAuthenticated(resp);
      setPassword("");
      setTotpCode("");
      resolveReauth(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Re-authentication failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ModalDialog
      open={reauthOpen}
      title="Confirm your identity"
      description="Fresh authentication is required for this sensitive action."
      onClose={handleClose}
      maxWidthClass="max-w-md"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && <ErrorBanner message={error} />}
        <div>
          <label htmlFor="reauth-password" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
            Current password
          </label>
          <input
            id="reauth-password"
            type="password"
            required
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="cc-input"
          />
        </div>
        {user?.totp_enabled && (
          <div>
            <label htmlFor="reauth-totp" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
              Authenticator or recovery code
            </label>
            <input
              id="reauth-totp"
              type="text"
              required
              inputMode="numeric"
              autoComplete="one-time-code"
              value={totpCode}
              onChange={(e) => setTotpCode(e.target.value)}
              className="cc-input font-mono"
              placeholder="6-digit code or XXXX-XXXX-XXXX-XXXX"
            />
          </div>
        )}
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={handleClose} className="cc-btn-secondary">
            Cancel
          </button>
          <button type="submit" disabled={submitting} className="cc-btn-primary">
            {submitting ? "Verifying..." : "Verify"}
          </button>
        </div>
      </form>
    </ModalDialog>
  );
}
