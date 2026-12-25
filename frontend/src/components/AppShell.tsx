import { useEffect, useState, type ComponentType, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import {
  Clock,
  Cloud,
  Download,
  Folder,
  FolderKanban,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  Search,
  Settings,
  Sun,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { useAuth } from "../app/AuthContext";
import { useHeartbeat, type ConnectionStatus } from "../app/HeartbeatContext";
import { useTheme } from "../app/ThemeContext";
import { CommandPalette } from "./CommandPalette";
import { ReauthDialog } from "./ReauthDialog";
import { StaleNotice } from "./StateViews";
import { TransferQueuePanel } from "./TransferQueuePanel";

interface NavEntry {
  to: string;
  label: string;
  shortLabel: string;
  icon: ComponentType<{ className?: string }>;
  adminOnly?: boolean;
  mobileTab?: boolean;
}

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

const NAV_ITEMS: readonly NavEntry[] = [
  { to: "/dashboard", label: "Dashboard", shortLabel: "Home", icon: LayoutDashboard, mobileTab: true },
  { to: "/files", label: "My Files", shortLabel: "Files", icon: Folder, mobileTab: true },
  { to: "/shared", label: "Shared Folders", shortLabel: "Shared", icon: FolderKanban },
  { to: "/recent", label: "Recent Files", shortLabel: "Recent", icon: Clock, mobileTab: true },
  { to: "/trash", label: "Trash", shortLabel: "Trash", icon: Trash2, mobileTab: true },
  { to: "/users", label: "User Management", shortLabel: "Users", icon: Users, adminOnly: true },
  { to: "/settings", label: "Settings", shortLabel: "Settings", icon: Settings, mobileTab: true },
];

const STATUS_META: Record<ConnectionStatus, { label: string; badgeClass: string }> = {
  connected: {
    label: "Server Connected",
    badgeClass:
      "border-emerald-500/30 bg-emerald-500/15 text-emerald-700 hover:bg-emerald-500/20 dark:border-emerald-400/30 dark:bg-emerald-500/20 dark:text-emerald-300 dark:hover:bg-emerald-500/30",
  },
  reconnecting: {
    label: "Reconnecting",
    badgeClass:
      "border-amber-500/30 bg-amber-500/15 text-amber-800 hover:bg-amber-500/20 dark:border-amber-400/30 dark:bg-amber-500/20 dark:text-amber-300 dark:hover:bg-amber-500/30",
  },
  disconnected: {
    label: "Server Disconnected",
    badgeClass:
      "border-rose-500/30 bg-rose-500/15 text-rose-700 hover:bg-rose-500/20 dark:border-rose-400/30 dark:bg-rose-500/20 dark:text-rose-300 dark:hover:bg-rose-500/30",
  },
  storage_unavailable: {
    label: "Storage Unavailable",
    badgeClass:
      "border-rose-500/30 bg-rose-500/15 text-rose-700 hover:bg-rose-500/20 dark:border-rose-400/30 dark:bg-rose-500/20 dark:text-rose-300 dark:hover:bg-rose-500/30",
  },
  server_error: {
    label: "Server Error",
    badgeClass:
      "border-rose-500/30 bg-rose-500/15 text-rose-700 hover:bg-rose-500/20 dark:border-rose-400/30 dark:bg-rose-500/20 dark:text-rose-300 dark:hover:bg-rose-500/30",
  },
};

function BrandMark() {
  return (
    <div className="flex items-center gap-2.5">
      <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm">
        <Cloud className="h-5 w-5" aria-hidden="true" />
      </div>
      <div className="leading-tight">
        <span className="block text-sm font-bold tracking-tight text-slate-900 dark:text-white">
          CrownCloud
        </span>
        <span className="block text-[11px] font-medium text-slate-500 dark:text-slate-400">
          Personal Drive OS
        </span>
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const heartbeat = useHeartbeat();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    const onBeforeInstall = (e: Event) => {
      e.preventDefault();
      setInstallPrompt(e as BeforeInstallPromptEvent);
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
    };
  }, []);

  const handleInstallPwa = async () => {
    if (!installPrompt) return;
    await installPrompt.prompt();
    const choice = await installPrompt.userChoice;
    if (choice.outcome === "accepted") {
      setInstallPrompt(null);
    }
  };

  const visibleNav = NAV_ITEMS.filter((item) => !item.adminOnly || user?.role === "admin");
  const mobileTabs = visibleNav.filter((item) => item.mobileTab);
  const statusInfo = STATUS_META[heartbeat.status];
  const initials = (user?.email ?? "CC").slice(0, 2).toUpperCase();

  const renderNavLinks = (onSelect?: () => void) => (
    <nav aria-label="Main navigation" className="space-y-1 p-3">
      {visibleNav.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.to}
            to={item.to}
            onClick={onSelect}
            className={({ isActive }) =>
              `group relative flex cursor-pointer items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium transition-all duration-150 ${
                isActive
                  ? "bg-blue-50 text-blue-700 shadow-[inset_0_0_0_1px_rgba(37,99,235,0.18)] dark:bg-blue-500/15 dark:text-blue-200 dark:shadow-[inset_0_0_0_1px_rgba(96,165,250,0.28)]"
                  : "text-slate-600 hover:bg-slate-100/80 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-white/[0.05] dark:hover:text-slate-100"
              }`
            }
          >
            {({ isActive }) => (
              <>
                <Icon
                  className={`h-4 w-4 shrink-0 transition-colors ${
                    isActive
                      ? "text-blue-600 dark:text-blue-400"
                      : "text-slate-400 group-hover:text-slate-700 dark:text-slate-500 dark:group-hover:text-slate-200"
                  }`}
                />
                <span>{item.label}</span>
              </>
            )}
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <div className="cc-canvas flex min-h-screen w-full overflow-x-clip text-slate-900 dark:text-slate-100">
      <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col border-r border-slate-200/80 bg-white/75 backdrop-blur-2xl lg:flex dark:border-white/[0.07] dark:bg-slate-950/65">
        <div className="flex h-16 items-center border-b border-slate-200/70 px-4 dark:border-white/[0.07]">
          <BrandMark />
        </div>
        <div className="flex-1 overflow-y-auto">{renderNavLinks()}</div>
        <div className="border-t border-slate-200/70 p-3.5 dark:border-white/[0.07]">
          <div className="cc-surface-subtle flex items-center gap-3 rounded-xl p-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-600 text-xs font-bold text-white">
              {initials}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-semibold text-slate-900 dark:text-slate-100">{user?.email}</p>
              <div className="mt-0.5 flex items-center gap-1.5">
                <span className="inline-flex items-center rounded-md bg-blue-50 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-blue-700 uppercase dark:bg-blue-500/15 dark:text-blue-300">
                  {user?.role}
                </span>
                <span className="font-mono text-[10px] font-medium text-slate-500 dark:text-slate-400">
                  {user?.capability_mask}
                </span>
              </div>
            </div>
          </div>
        </div>
      </aside>

      {drawerOpen && (
        <div
          className="fixed inset-0 z-50 flex bg-slate-950/60 backdrop-blur-sm lg:hidden"
          role="presentation"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setDrawerOpen(false);
          }}
        >
          <aside
            aria-label="Mobile navigation drawer"
            className="flex w-72 flex-col border-r border-slate-200/80 bg-white/95 shadow-2xl backdrop-blur-2xl dark:border-white/10 dark:bg-slate-950/95"
          >
            <div className="flex h-16 items-center justify-between border-b border-slate-200/70 px-4 dark:border-white/[0.07]">
              <BrandMark />
              <button
                type="button"
                onClick={() => setDrawerOpen(false)}
                aria-label="Close navigation menu"
                className="cursor-pointer rounded-lg p-1.5 text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-white/10 dark:hover:text-white"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto">{renderNavLinks(() => setDrawerOpen(false))}</div>
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-slate-200/75 bg-white/70 px-4 backdrop-blur-2xl sm:px-6 dark:border-white/[0.07] dark:bg-slate-950/60">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              aria-label="Open navigation menu"
              className="cursor-pointer rounded-xl p-2 text-slate-600 transition-colors hover:bg-slate-100 lg:hidden dark:text-slate-300 dark:hover:bg-white/10"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="lg:hidden">
              <BrandMark />
            </div>

            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="hidden h-9 w-64 cursor-pointer items-center justify-between rounded-xl border border-slate-200/90 bg-white/85 px-3 text-xs text-slate-500 shadow-xs transition-all hover:border-blue-400/70 hover:text-slate-700 md:inline-flex dark:border-white/10 dark:bg-slate-900/80 dark:text-slate-400 dark:hover:border-blue-400/50 dark:hover:text-slate-200"
            >
              <span className="flex items-center gap-2">
                <Search className="h-3.5 w-3.5" />
                <span>Quick search & commands...</span>
              </span>
              <kbd className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-500 dark:bg-white/[0.08] dark:text-slate-400">
                Ctrl K
              </kbd>
            </button>
          </div>

          <div className="flex shrink-0 items-center gap-2 sm:gap-2.5">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              aria-label="Open command palette"
              className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl border border-slate-200/90 bg-white/85 text-slate-700 shadow-xs transition-all hover:border-blue-400 hover:text-blue-600 md:hidden dark:border-white/10 dark:bg-slate-900/80 dark:text-slate-200"
            >
              <Search className="h-4 w-4" />
            </button>

            {installPrompt && (
              <button
                type="button"
                onClick={() => void handleInstallPwa()}
                className="inline-flex h-9 shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-xl border border-blue-500/30 bg-blue-500/15 px-3 text-xs font-semibold text-blue-700 transition-colors hover:bg-blue-500/20 dark:border-blue-400/30 dark:text-blue-300"
              >
                <Download className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Install App</span>
              </button>
            )}

            <button
              type="button"
              onClick={heartbeat.pollNow}
              title={
                heartbeat.lastReceivedAt
                  ? `Last heartbeat: ${new Date(heartbeat.lastReceivedAt).toLocaleTimeString()}`
                  : "Check server status"
              }
              className={`inline-flex h-9 shrink-0 cursor-pointer items-center whitespace-nowrap rounded-xl border px-3 text-xs font-semibold shadow-xs transition-all sm:px-3.5 ${statusInfo.badgeClass}`}
            >
              <span>{statusInfo.label}</span>
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl border border-slate-200/90 bg-white/85 text-slate-700 shadow-xs transition-all hover:border-blue-400 hover:text-blue-600 dark:border-white/10 dark:bg-slate-900/80 dark:text-slate-200 dark:hover:border-blue-400/50 dark:hover:text-blue-300"
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            <button
              type="button"
              onClick={() => void logout()}
              className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-xl border border-slate-200/90 bg-white/85 px-3 text-xs font-medium text-slate-700 shadow-xs transition-all hover:border-rose-300 hover:bg-rose-50 hover:text-rose-700 dark:border-white/10 dark:bg-slate-900/80 dark:text-slate-200 dark:hover:border-rose-500/40 dark:hover:bg-rose-950/40 dark:hover:text-rose-300"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 space-y-5 p-4 pb-24 sm:p-6 sm:pb-24 lg:p-8 lg:pb-8">
          <StaleNotice visible={heartbeat.stale} />
          {children}
        </main>
      </div>

      <nav
        aria-label="Mobile quick navigation"
        className="fixed inset-x-0 bottom-0 z-30 flex items-center justify-around border-t border-slate-200/80 bg-white/90 px-2 py-1.5 backdrop-blur-xl lg:hidden dark:border-white/10 dark:bg-slate-950/90"
      >
        {mobileTabs.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) =>
                `flex flex-col items-center gap-0.5 rounded-xl px-3 py-1 text-[10px] font-semibold transition-colors ${
                  isActive ? "text-blue-600 dark:text-blue-400" : "text-slate-500 dark:text-slate-400"
                }`
              }
            >
              <Icon className="h-5 w-5" />
              <span>{item.shortLabel}</span>
            </NavLink>
          );
        })}
      </nav>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <TransferQueuePanel />
      <ReauthDialog />
    </div>
  );
}
