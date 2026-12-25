import { useState, type FormEvent } from "react";
import QRCode from "qrcode";
import { ShieldCheck } from "lucide-react";
import { ApiError, api } from "../../api/client";
import type { TotpEnrollResponse } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { useTheme } from "../../app/ThemeContext";
import { ErrorBanner } from "../../components/StateViews";
import { ServerMonitoringPanel } from "../monitoring/ServerMonitoringPanel";

export function SettingsPage() {
  const { user, setAuthenticated, refreshMe, requestFreshAuth } = useAuth();
  const { theme, setTheme } = useTheme();

  // Password update
  const [curPw, setCurPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [pwMsg, setPwMsg] = useState<string | null>(null);
  const [pwError, setPwError] = useState<string | null>(null);

  // MFA enrollment & recovery codes (rendered 100% locally — zero external QR services)
  const [enrollData, setEnrollData] = useState<TotpEnrollResponse | null>(null);
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [confirmCode, setConfirmCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [mfaError, setMfaError] = useState<string | null>(null);

  const runWithReauth = async <T,>(fn: () => Promise<T>): Promise<T | null> => {
    setMfaError(null);
    try {
      return await fn();
    } catch (err) {
      if (err instanceof ApiError && err.status === 403 && err.code === "reauth_required") {
        const ok = await requestFreshAuth();
        if (!ok) return null;
        try {
          return await fn();
        } catch (retryErr) {
          setMfaError(retryErr instanceof ApiError ? retryErr.detail : "Action failed.");
          return null;
        }
      }
      setMfaError(err instanceof ApiError ? err.detail : "Action failed.");
      return null;
    }
  };

  const handleChangePassword = async (e: FormEvent) => {
    e.preventDefault();
    setPwError(null);
    setPwMsg(null);
    try {
      const resp = await api.changePassword({ current_password: curPw, new_password: newPw });
      setAuthenticated(resp);
      setCurPw("");
      setNewPw("");
      setPwMsg("Password updated and all other sessions revoked.");
    } catch (err) {
      setPwError(err instanceof ApiError ? err.detail : "Unable to update password.");
    }
  };

  const handleStartEnroll = async () => {
    setRecoveryCodes(null);
    const data = await runWithReauth(() => api.totpEnroll());
    if (!data) return;
    setEnrollData(data);
    try {
      // Render otpauth QR strictly locally via canvas/dataURL (zero network calls!)
      const url = await QRCode.toDataURL(data.otpauth_uri, { width: 192, margin: 1 });
      setQrDataUrl(url);
    } catch {
      setQrDataUrl(null);
    }
  };

  const handleConfirmEnroll = async (e: FormEvent) => {
    e.preventDefault();
    if (!enrollData) return;
    const res = await runWithReauth(() =>
      api.totpConfirm({ factor_id: enrollData.factor_id, code: confirmCode.trim() }),
    );
    if (!res) return;
    setEnrollData(null);
    setQrDataUrl(null);
    setConfirmCode("");
    setRecoveryCodes(res.recovery_codes);
    await refreshMe();
  };

  const handleRotateRecovery = async () => {
    const res = await runWithReauth(() => api.rotateRecoveryCodes());
    if (res) setRecoveryCodes(res.recovery_codes);
  };

  const handleDisableTotp = async () => {
    const res = await runWithReauth(() => api.totpDisable());
    if (res !== null) {
      setEnrollData(null);
      setQrDataUrl(null);
      setRecoveryCodes(null);
      await refreshMe();
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900 dark:text-slate-100">Settings</h1>
        <p className="text-sm text-slate-600 dark:text-slate-400">
          Account security, appearance preference, and server monitoring.
        </p>
      </div>

      {/* Appearance */}
      <section className="cc-surface rounded-lg p-5">
        <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Appearance</h2>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
          Theme preference is the only setting stored in browser localStorage.
        </p>
        <div className="mt-3 flex gap-2">
          <button
            type="button"
            onClick={() => setTheme("light")}
            className={theme === "light" ? "cc-btn-primary" : "cc-btn-secondary"}
          >
            Light
          </button>
          <button
            type="button"
            onClick={() => setTheme("dark")}
            className={theme === "dark" ? "cc-btn-primary" : "cc-btn-secondary"}
          >
            Dark
          </button>
        </div>
      </section>

      {/* Two-Factor Authentication (Local TOTP QR + One-Time Recovery Codes) */}
      <section aria-labelledby="mfa-heading" className="cc-surface space-y-4 rounded-lg p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-blue-600" aria-hidden="true" />
            <h2 id="mfa-heading" className="text-base font-semibold text-slate-900 dark:text-slate-100">
              Two-Factor Authentication (TOTP)
            </h2>
          </div>
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-300">
            {user?.totp_enabled ? "Enabled" : "Not enabled"}
          </span>
        </div>

        {mfaError && <ErrorBanner message={mfaError} />}

        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => void handleStartEnroll()} className="cc-btn-primary">
            {user?.totp_enabled ? "Replace authenticator" : "Set up authenticator"}
          </button>
          {user?.totp_enabled && (
            <>
              <button type="button" onClick={() => void handleRotateRecovery()} className="cc-btn-secondary">
                Rotate recovery codes
              </button>
              <button type="button" onClick={() => void handleDisableTotp()} className="cc-btn-danger">
                Disable TOTP
              </button>
            </>
          )}
        </div>

        {enrollData && (
          <div className="cc-surface-subtle space-y-4 rounded-md p-4">
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
              Scan this locally generated QR code with your authenticator app, then enter a 6-digit code to activate:
            </p>
            <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center">
              {qrDataUrl && (
                <img
                  src={qrDataUrl}
                  alt="Local TOTP authenticator QR code"
                  className="h-44 w-44 rounded border border-slate-200 bg-white p-2"
                />
              )}
              <div className="space-y-1 text-xs">
                <p className="text-slate-600 dark:text-slate-400">Manual secret (SHA-1, 6 digits, 30s):</p>
                <p className="break-all rounded bg-slate-200 px-2 py-1 font-mono text-slate-900 dark:bg-slate-800 dark:text-slate-100">
                  {enrollData.secret_base32}
                </p>
              </div>
            </div>
            <form onSubmit={handleConfirmEnroll} className="flex flex-wrap items-end gap-2">
              <div>
                <label htmlFor="totp-confirm-code" className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
                  6-digit confirmation code
                </label>
                <input
                  id="totp-confirm-code"
                  type="text"
                  required
                  pattern="\d{6}"
                  maxLength={6}
                  value={confirmCode}
                  onChange={(e) => setConfirmCode(e.target.value)}
                  className="cc-input w-40 font-mono"
                  placeholder="123456"
                />
              </div>
              <button type="submit" className="cc-btn-primary">
                Confirm & activate
              </button>
            </form>
          </div>
        )}

        {recoveryCodes && (
          <div className="rounded-md border border-amber-300 bg-amber-50 p-4 dark:border-amber-800 dark:bg-amber-950/50">
            <h3 className="text-sm font-semibold text-amber-900 dark:text-amber-200">
              Save these recovery codes offline now (shown once)
            </h3>
            <ul className="mt-2 grid grid-cols-1 gap-1.5 font-mono text-xs text-slate-900 sm:grid-cols-2 dark:text-slate-100">
              {recoveryCodes.map((code) => (
                <li key={code} className="rounded bg-white px-2.5 py-1 dark:bg-slate-900">
                  {code}
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      {/* Change Password */}
      <section className="cc-surface rounded-lg p-5">
        <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Change Password</h2>
        <form onSubmit={handleChangePassword} className="mt-3 max-w-md space-y-3">
          {pwError && <ErrorBanner message={pwError} />}
          {pwMsg && (
            <p role="status" className="rounded-md bg-emerald-50 px-3 py-2 text-xs text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
              {pwMsg}
            </p>
          )}
          <div>
            <label htmlFor="set-cur-pw" className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
              Current password
            </label>
            <input
              id="set-cur-pw"
              type="password"
              required
              autoComplete="current-password"
              value={curPw}
              onChange={(e) => setCurPw(e.target.value)}
              className="cc-input"
            />
          </div>
          <div>
            <label htmlFor="set-new-pw" className="mb-1 block text-xs font-medium text-slate-700 dark:text-slate-300">
              New passphrase (min 12 chars)
            </label>
            <input
              id="set-new-pw"
              type="password"
              required
              minLength={12}
              autoComplete="new-password"
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              className="cc-input"
            />
          </div>
          <button type="submit" className="cc-btn-primary">
            Update password
          </button>
        </form>
      </section>

      {/* Server Monitoring inside Settings (admin only) */}
      {user?.role === "admin" && <ServerMonitoringPanel />}
    </div>
  );
}
