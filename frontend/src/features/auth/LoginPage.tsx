import { useState, type FormEvent } from "react";
import { Navigate } from "react-router-dom";
import { ArrowRight, Cloud, KeyRound, Lock, Mail, Moon, ShieldCheck, Sun } from "lucide-react";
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
    <div className="cc-canvas relative flex min-h-screen flex-col items-center justify-center overflow-hidden px-4 py-12">
      <div className="fixed top-5 right-5 z-20">
        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          className="flex h-10 w-10 cursor-pointer items-center justify-center rounded-xl border border-slate-200/90 bg-white/85 text-slate-700 shadow-sm backdrop-blur-xl transition-all hover:border-indigo-300 hover:text-indigo-600 dark:border-white/10 dark:bg-slate-900/80 dark:text-slate-200 dark:hover:border-indigo-500/40"
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>

      <div className="cc-animate-in relative z-10 w-full max-w-md space-y-6">
        <div className="flex flex-col items-center text-center">
          <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-blue-600 text-white shadow-md">
            <Cloud className="h-7 w-7" aria-hidden="true" />
          </div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">CrownCloud</h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Your private self-hosted cloud drive
          </p>
        </div>

        <div className="cc-surface rounded-3xl p-7 shadow-2xl">
          {step === "credentials" && (
            <form onSubmit={handleCredentialsSubmit} className="space-y-5">
              <div>
                <h2 className="text-lg font-semibold tracking-tight text-slate-900 dark:text-white">
                  Welcome back
                </h2>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                  Sign in to access your live drive workspace.
                </p>
              </div>
              {error && <ErrorBanner message={error} />}
              <div className="space-y-3.5">
                <div>
                  <label htmlFor="login-email" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
                    Email address
                  </label>
                  <div className="relative">
                    <Mail
                      className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-400"
                      aria-hidden="true"
                    />
                    <input
                      id="login-email"
                      type="email"
                      required
                      autoComplete="username"
                      placeholder="you@example.com"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      className="cc-input pl-10"
                    />
                  </div>
                </div>
                <div>
                  <label htmlFor="login-password" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
                    Password
                  </label>
                  <div className="relative">
                    <Lock
                      className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-400"
                      aria-hidden="true"
                    />
                    <input
                      id="login-password"
                      type="password"
                      required
                      autoComplete="current-password"
                      placeholder="Enter your password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      className="cc-input pl-10"
                    />
                  </div>
                </div>
              </div>
              <button type="submit" disabled={submitting} className="cc-btn-primary h-11 w-full">
                <span>{submitting ? "Signing in..." : "Sign in"}</span>
                {!submitting && <ArrowRight className="h-4 w-4" aria-hidden="true" />}
              </button>
            </form>
          )}

          {step === "totp_verify" && (
            <form onSubmit={handleMfaSubmit} className="space-y-5">
              <div className="flex items-start gap-3">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-500/15 dark:text-indigo-400">
                  <ShieldCheck className="h-5 w-5" aria-hidden="true" />
                </div>
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                    Two-factor verification
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    Enter your 6-digit authenticator code or a single-use recovery code.
                  </p>
                </div>
              </div>
              {error && <ErrorBanner message={error} />}
              <div>
                <label htmlFor="mfa-code" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
                  Verification code
                </label>
                <div className="relative">
                  <KeyRound
                    className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-slate-400"
                    aria-hidden="true"
                  />
                  <input
                    id="mfa-code"
                    type="text"
                    required
                    autoComplete="one-time-code"
                    value={mfaCode}
                    onChange={(e) => setMfaCode(e.target.value)}
                    className="cc-input pl-10 font-mono"
                    placeholder="123456 or XXXX-XXXX-XXXX-XXXX"
                  />
                </div>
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
            <form onSubmit={handlePasswordChangeSubmit} className="space-y-5">
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Set new passphrase
                </h2>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                  Choose a unique passphrase of at least 12 characters before continuing.
                </p>
              </div>
              {error && <ErrorBanner message={error} />}
              <div className="space-y-3.5">
                <div>
                  <label htmlFor="new-pw" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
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
                  <label htmlFor="confirm-pw" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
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
              </div>
              <button type="submit" disabled={submitting} className="cc-btn-primary h-11 w-full">
                {submitting ? "Updating..." : "Update password and sign in"}
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
