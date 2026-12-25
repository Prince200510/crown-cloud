import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { Check, Copy, KeyRound, Link2, Moon, Palette, ShieldCheck, Sun, Trash2 } from "lucide-react";
import { ApiError, api } from "../../api/client";
import type { TotpEnrollResponse } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { formatDateTime } from "../../app/format";
import { useTheme } from "../../app/ThemeContext";
import { ErrorBanner } from "../../components/StateViews";
import { ServerMonitoringPanel } from "../monitoring/ServerMonitoringPanel";

export function SettingsPage() {
  const { user, setAuthenticated, refreshMe, requestFreshAuth } = useAuth();
  const { theme, setTheme } = useTheme();
  const queryClient = useQueryClient();
  const [copiedToken, setCopiedToken] = useState<string | null>(null);

  const sharesQuery = useQuery({
    queryKey: ["shares"],
    queryFn: () => api.listShares(),
  });

  const revokeShareMut = useMutation({
    mutationFn: (token: string) => api.revokeShare(token),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["shares"] });
    },
  });

  const [curPw, setCurPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [pwMsg, setPwMsg] = useState<string | null>(null);
  const [pwError, setPwError] = useState<string | null>(null);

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
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl dark:text-white">
          Settings
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Workspace appearance, account security, and live host monitoring.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <section className="cc-surface rounded-2xl p-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-500/15 dark:text-indigo-400">
              <Palette className="h-4 w-4" aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">Appearance</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Choose your visual theme (stored locally in browser).
              </p>
            </div>
          </div>

          <div className="mt-5 grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => setTheme("light")}
              className={`flex cursor-pointer flex-col items-start gap-2 rounded-2xl border p-4 text-left transition-all ${
                theme === "light"
                  ? "border-indigo-500 bg-indigo-50/70 ring-2 ring-indigo-500/20 dark:bg-indigo-500/15"
                  : "border-slate-200 bg-white/80 hover:border-slate-300 dark:border-white/10 dark:bg-slate-950/60 dark:hover:border-white/20"
              }`}
            >
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-100 text-amber-600">
                <Sun className="h-4 w-4" />
              </div>
              <div>
                <p className="text-sm font-semibold text-slate-900 dark:text-white">Light</p>
                <p className="text-[11px] text-slate-500 dark:text-slate-400">Crisp daylight glass</p>
              </div>
            </button>

            <button
              type="button"
              onClick={() => setTheme("dark")}
              className={`flex cursor-pointer flex-col items-start gap-2 rounded-2xl border p-4 text-left transition-all ${
                theme === "dark"
                  ? "border-indigo-500 bg-indigo-50/70 ring-2 ring-indigo-500/20 dark:bg-indigo-500/15"
                  : "border-slate-200 bg-white/80 hover:border-slate-300 dark:border-white/10 dark:bg-slate-950/60 dark:hover:border-white/20"
              }`}
            >
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-950 text-indigo-300">
                <Moon className="h-4 w-4" />
              </div>
              <div>
                <p className="text-sm font-semibold text-slate-900 dark:text-white">Dark</p>
                <p className="text-[11px] text-slate-500 dark:text-slate-400">Obsidian space glass</p>
              </div>
            </button>
          </div>
        </section>

        <section className="cc-surface rounded-2xl p-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
              <KeyRound className="h-4 w-4" aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">Change Password</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Updating revokes all other active sessions.
              </p>
            </div>
          </div>

          <form onSubmit={handleChangePassword} className="mt-4 space-y-3">
            {pwError && <ErrorBanner message={pwError} />}
            {pwMsg && (
              <p
                role="status"
                className="rounded-xl bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
              >
                {pwMsg}
              </p>
            )}
            <div>
              <label htmlFor="set-cur-pw" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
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
              <label htmlFor="set-new-pw" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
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
      </div>

      <section aria-labelledby="mfa-heading" className="cc-surface space-y-4 rounded-2xl p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 dark:bg-emerald-500/15 dark:text-emerald-400">
              <ShieldCheck className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h2 id="mfa-heading" className="text-base font-semibold text-slate-900 dark:text-white">
                Two-Factor Authentication (TOTP)
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Local offline QR enrollment with single-use recovery codes.
              </p>
            </div>
          </div>
          <span
            className={`rounded-full px-3 py-1 text-xs font-semibold ${
              user?.totp_enabled
                ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
                : "bg-slate-100 text-slate-600 dark:bg-white/[0.08] dark:text-slate-300"
            }`}
          >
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
          <div className="cc-surface-subtle space-y-4 rounded-2xl p-5">
            <p className="text-sm font-medium text-slate-900 dark:text-white">
              Scan this locally generated QR code with your authenticator app, then enter a 6-digit code to activate:
            </p>
            <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center">
              {qrDataUrl && (
                <img
                  src={qrDataUrl}
                  alt="Local TOTP authenticator QR code"
                  className="h-44 w-44 rounded-xl border border-slate-200 bg-white p-2 shadow-sm"
                />
              )}
              <div className="space-y-1.5 text-xs">
                <p className="text-slate-500 dark:text-slate-400">Manual secret (SHA-1, 6 digits, 30s):</p>
                <p className="break-all rounded-xl bg-slate-200/80 px-3 py-2 font-mono text-slate-900 dark:bg-slate-800 dark:text-slate-100">
                  {enrollData.secret_base32}
                </p>
              </div>
            </div>
            <form onSubmit={handleConfirmEnroll} className="flex flex-wrap items-end gap-2.5">
              <div>
                <label htmlFor="totp-confirm-code" className="mb-1 block text-xs font-semibold text-slate-700 dark:text-slate-300">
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
                  className="cc-input w-44 font-mono"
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
          <div className="rounded-2xl border border-amber-300/80 bg-amber-50/90 p-5 dark:border-amber-500/30 dark:bg-amber-950/40">
            <h3 className="text-sm font-semibold text-amber-900 dark:text-amber-200">
              Save these recovery codes offline now (shown once)
            </h3>
            <ul className="mt-3 grid grid-cols-1 gap-2 font-mono text-xs text-slate-900 sm:grid-cols-2 dark:text-slate-100">
              {recoveryCodes.map((code) => (
                <li key={code} className="rounded-xl bg-white/90 px-3 py-1.5 dark:bg-slate-900/90">
                  {code}
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <section aria-labelledby="active-shares-heading" className="cc-surface space-y-4 rounded-2xl p-6">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
              <Link2 className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <h2 id="active-shares-heading" className="text-base font-semibold text-slate-900 dark:text-white">
                Active Share Links
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Manage or revoke temporary public links created from your drive.
              </p>
            </div>
          </div>
          <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-600 dark:bg-white/[0.08] dark:text-slate-300">
            {sharesQuery.data?.items.length ?? 0} active
          </span>
        </div>

        {!sharesQuery.data || sharesQuery.data.items.length === 0 ? (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            No active share links. Right-click any file or folder in My Files to create one.
          </p>
        ) : (
          <ul className="divide-y divide-slate-200/70 text-xs dark:divide-white/[0.06]">
            {sharesQuery.data.items.map((item) => (
              <li key={item.token} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="truncate font-semibold text-slate-900 dark:text-white">
                    {item.name}{" "}
                    <span className="ml-1 rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-500 dark:bg-white/[0.08] dark:text-slate-300">
                      {item.kind}
                    </span>
                    {item.has_password && (
                      <span className="ml-1 rounded bg-blue-50 px-1.5 py-0.5 text-[10px] font-semibold text-blue-700 dark:bg-blue-500/15 dark:text-blue-300">
                        Password
                      </span>
                    )}
                  </p>
                  <p className="mt-0.5 text-slate-500 dark:text-slate-400">
                    Expires {formatDateTime(item.expires_at)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      void navigator.clipboard.writeText(item.url);
                      setCopiedToken(item.token);
                      setTimeout(() => setCopiedToken(null), 2000);
                    }}
                    className="cc-btn-secondary h-8 px-2.5 text-xs"
                  >
                    {copiedToken === item.token ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                    <span>{copiedToken === item.token ? "Copied" : "Copy"}</span>
                  </button>
                  <button
                    type="button"
                    disabled={revokeShareMut.isPending}
                    onClick={() => revokeShareMut.mutate(item.token)}
                    className="cc-btn-danger h-8 px-2.5 text-xs"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span>Revoke</span>
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {user?.role === "admin" && <ServerMonitoringPanel />}
    </div>
  );
}
