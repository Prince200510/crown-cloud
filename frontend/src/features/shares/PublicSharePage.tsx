import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Cloud, Download, File as FileIcon, Folder, Lock, Moon, Sun } from "lucide-react";
import { ApiError, api } from "../../api/client";
import { formatBytes, formatDateTime } from "../../app/format";
import { useTheme } from "../../app/ThemeContext";
import { ErrorBanner, LoadingState } from "../../components/StateViews";

export function PublicSharePage() {
  const { token = "" } = useParams();
  const { theme, toggleTheme } = useTheme();
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [unlockError, setUnlockError] = useState<string | null>(null);
  const [unlocking, setUnlocking] = useState(false);

  const metaQuery = useQuery({
    queryKey: ["public-share", token, accessToken],
    queryFn: () => api.getPublicShare(token, accessToken),
    enabled: Boolean(token),
    retry: false,
  });

  const handleUnlock = async (e: FormEvent) => {
    e.preventDefault();
    setUnlockError(null);
    setUnlocking(true);
    try {
      const res = await api.unlockPublicShare(token, password);
      setAccessToken(res.access_token);
      setPassword("");
    } catch (err) {
      setUnlockError(err instanceof ApiError ? err.detail : "Incorrect password.");
    } finally {
      setUnlocking(false);
    }
  };

  const data = metaQuery.data;
  const mime = (data?.detected_mime ?? "").toLowerCase();
  const isImage = data?.unlocked && data.kind === "file" && mime.startsWith("image/");
  const isVideo = data?.unlocked && data.kind === "file" && (mime === "video/mp4" || mime === "video/webm");
  const downloadHref = data ? api.publicShareDownloadUrl(token, accessToken, false) : "#";
  const inlineHref = data ? api.publicShareDownloadUrl(token, accessToken, true) : "#";

  return (
    <div className="cc-canvas flex min-h-screen flex-col items-center justify-center px-4 py-12">
      <div className="fixed top-5 right-5 z-20">
        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
          className="flex h-10 w-10 cursor-pointer items-center justify-center rounded-xl border border-slate-200/90 bg-white/85 text-slate-700 shadow-sm backdrop-blur-xl dark:border-white/10 dark:bg-slate-900/80 dark:text-slate-200"
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </div>

      <div className="w-full max-w-2xl space-y-5">
        <div className="flex flex-col items-center text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-600 text-white shadow-md">
            <Cloud className="h-6 w-6" />
          </div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900 dark:text-white">CrownCloud Shared Link</h1>
        </div>

        {metaQuery.isPending ? (
          <LoadingState label="Loading shared item..." />
        ) : metaQuery.isError || !data ? (
          <div className="cc-surface rounded-2xl p-6">
            <ErrorBanner
              message={
                metaQuery.error instanceof ApiError
                  ? metaQuery.error.detail
                  : "This share link is invalid or has expired."
              }
            />
          </div>
        ) : !data.unlocked ? (
          <div className="cc-surface mx-auto max-w-md rounded-2xl p-6">
            <div className="mb-4 flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
                <Lock className="h-5 w-5" />
              </div>
              <div className="min-w-0">
                <h2 className="truncate text-base font-semibold text-slate-900 dark:text-white">{data.name}</h2>
                <p className="text-xs text-slate-500 dark:text-slate-400">Password required to access</p>
              </div>
            </div>
            <form onSubmit={handleUnlock} className="space-y-4">
              {unlockError && <ErrorBanner message={unlockError} />}
              <div>
                <label htmlFor="share-unlock-pw" className="mb-1.5 block text-xs font-semibold text-slate-700 dark:text-slate-300">
                  Share password
                </label>
                <input
                  id="share-unlock-pw"
                  type="password"
                  required
                  autoFocus
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="cc-input"
                  placeholder="Enter password"
                />
              </div>
              <button type="submit" disabled={unlocking} className="cc-btn-primary h-10 w-full">
                {unlocking ? "Unlocking..." : "Unlock Share"}
              </button>
            </form>
          </div>
        ) : (
          <div className="cc-surface space-y-5 rounded-2xl p-6">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex min-w-0 items-center gap-3">
                <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600 dark:bg-blue-500/15 dark:text-blue-400">
                  {data.kind === "folder" ? <Folder className="h-5 w-5" /> : <FileIcon className="h-5 w-5" />}
                </div>
                <div className="min-w-0">
                  <h2 className="truncate text-lg font-bold text-slate-900 dark:text-white">{data.name}</h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    {data.kind === "folder" ? "Folder archive (.zip)" : formatBytes(data.byte_count)} · Expires{" "}
                    {formatDateTime(data.expires_at)}
                  </p>
                </div>
              </div>
              <a href={downloadHref} download={data.kind === "folder" ? `${data.name}.zip` : data.name} className="cc-btn-primary">
                <Download className="h-4 w-4" />
                <span>{data.kind === "folder" ? "Download ZIP" : "Download"}</span>
              </a>
            </div>

            {isImage && (
              <div className="flex max-h-[65vh] items-center justify-center overflow-auto rounded-2xl border border-slate-200/80 bg-slate-950 p-3 dark:border-white/10">
                <img src={inlineHref} alt={data.name} className="max-h-[60vh] max-w-full rounded-lg object-contain" />
              </div>
            )}

            {isVideo && (
              <video controls className="max-h-[65vh] w-full rounded-2xl bg-black">
                <source src={inlineHref} type={mime} />
              </video>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
