import { useState, type FormEvent } from "react";
import { Navigate } from "react-router-dom";
import { Lock, Moon, ShieldCheck, Sun } from "lucide-react";
import { ApiError, api } from "../../api/client";
import { useAuth } from "../../app/AuthContext";
import { useTheme } from "../../app/ThemeContext";
import { ErrorBanner } from "../../components/StateViews";

type AuthStep = "credentials" | "totp_verify" | "password_change";

export function LoginPage() {
  const { user, setAuthenticated } = useAuth();
  const { theme, toggleTheme } = useTheme();

  const [step, setStep] = useState<AuthStep>("credentials");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challengeCsrf, setChallengeCsrf] = useState<string | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (user) {
    return <Navigate to="/dashboard" replace />;
  }

  const handleCredentialsSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const resp = await api.login({ email: email.trim(), password });
      setPassword("");
      if (resp.status === "authenticated") {
        setAuthenticated(resp);
        return;
      }
      setChallengeCsrf(resp.csrf_token);
      setStep(resp.next_step);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Sign-in failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleMfaSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!challengeCsrf) return;
    setError(null);
    setSubmitting(true);
    try {
      const resp = await api.verifyChallenge({ code: mfaCode.trim() }, challengeCsrf);
      setMfaCode("");
      if (resp.status === "authenticated") {
        setChallengeCsrf(null);
        setAuthenticated(resp);
        return;
      }
      setChallengeCsrf(resp.csrf_token);
      setStep(resp.next_step);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Verification failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const handlePasswordChangeSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!challengeCsrf) return;
    setError(null);
    if (newPassword !== confirmPassword) {
      setError("New passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      const resp = await api.changePassword({ new_password: newPassword }, challengeCsrf);
      setNewPassword("");
      setConfirmPassword("");
      setChallengeCsrf(null);
      setAuthenticated(resp);
    } catch (err) {
      if (err instanceof ApiError && err.errors && err.errors.length > 0) {
        setError(err.errors.map((fe) => fe.message).join(" "));
      } else {
        setError(err instanceof ApiError ? err.detail : "Password update failed.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-slate-50 px-4 py-10 dark:bg-slate-950">
      <div className="mb-4 flex w-full max-w-md items-center justify-between">
        <div className="flex items-center gap-2">
          <Lock className="h-5 w-5 text-blue-600" aria-hidden="true" />
          <h1 className="text-lg font-semibold text-slate-900 dark:text-slate-100">CrownCloud</h1>
        </div>
        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          className="rounded-md border border-slate-200 bg-white p-1.5 text-slate-700 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200"
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>

      <div className="cc-surface w-full max-w-md rounded-lg p-6">
        {step === "credentials" && (
          <form onSubmit={handleCredentialsSubmit} className="space-y-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">Sign in</h2>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                Enter your CrownCloud account credentials.
              </p>
            </div>
            {error && <ErrorBanner message={error} />}
            <div>
              <label htmlFor="login-email" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Email
              </label>
              <input
                id="login-email"
                type="email"
                required
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="cc-input"
              />
            </div>
            <div>
              <label htmlFor="login-password" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Password
              </label>
              <input
                id="login-password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="cc-input"
              />
            </div>
            <button type="submit" disabled={submitting} className="cc-btn-primary w-full">
              {submitting ? "Signing in..." : "Sign in"}
            </button>
          </form>
        )}

        {step === "totp_verify" && (
          <form onSubmit={handleMfaSubmit} className="space-y-4">
            <div className="flex items-start gap-2">
              <ShieldCheck className="mt-0.5 h-5 w-5 text-blue-600" aria-hidden="true" />
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                  Two-factor verification
                </h2>
                <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                  Enter the 6-digit code from your authenticator app or a single-use recovery code.
                </p>
              </div>
            </div>
            {error && <ErrorBanner message={error} />}
            <div>
              <label htmlFor="mfa-code" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Verification code
              </label>
              <input
                id="mfa-code"
                type="text"
                required
                autoComplete="one-time-code"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                className="cc-input font-mono"
                placeholder="123456 or XXXX-XXXX-XXXX-XXXX"
              />
            </div>
            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => {
                  setStep("credentials");
                  setChallengeCsrf(null);
                  setError(null);
                }}
                className="cc-btn-secondary"
              >
                Back
              </button>
              <button type="submit" disabled={submitting} className="cc-btn-primary">
                {submitting ? "Verifying..." : "Verify"}
              </button>
            </div>
          </form>
        )}

        {step === "password_change" && (
          <form onSubmit={handlePasswordChangeSubmit} className="space-y-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                Change password required
              </h2>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                Set a unique passphrase of at least 12 characters before continuing.
              </p>
            </div>
            {error && <ErrorBanner message={error} />}
            <div>
              <label htmlFor="new-pw" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                New passphrase
              </label>
              <input
                id="new-pw"
                type="password"
                required
                minLength={12}
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                className="cc-input"
              />
            </div>
            <div>
              <label htmlFor="confirm-pw" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Confirm passphrase
              </label>
              <input
                id="confirm-pw"
                type="password"
                required
                minLength={12}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                className="cc-input"
              />
            </div>
            <button type="submit" disabled={submitting} className="cc-btn-primary w-full">
              {submitting ? "Updating..." : "Update password and sign in"}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
