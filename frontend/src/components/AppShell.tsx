import { useState, type ComponentType, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import {
  Clock,
  Folder,
  FolderKanban,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  Settings,
  Sun,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { useAuth } from "../app/AuthContext";
import { useHeartbeat, type ConnectionStatus } from "../app/HeartbeatContext";
import { useTheme } from "../app/ThemeContext";
import { ReauthDialog } from "./ReauthDialog";
import { StaleNotice } from "./StateViews";
import { TransferQueuePanel } from "./TransferQueuePanel";

interface NavEntry {
  to: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  adminOnly?: boolean;
}

/**
 * Exact 7 navigation entries in mandated order:
 * 1. Dashboard, 2. My Files, 3. Shared Folders, 4. Recent Files, 5. Trash,
 * 6. User Management (admin only), 7. Settings.
 */
const NAV_ITEMS: readonly NavEntry[] = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { to: "/files", label: "My Files", icon: Folder },
  { to: "/shared", label: "Shared Folders", icon: FolderKanban },
  { to: "/recent", label: "Recent Files", icon: Clock },
  { to: "/trash", label: "Trash", icon: Trash2 },
  { to: "/users", label: "User Management", icon: Users, adminOnly: true },
  { to: "/settings", label: "Settings", icon: Settings },
];

const STATUS_META: Record<ConnectionStatus, { label: string; dotClass: string }> = {
  connected: { label: "Connected", dotClass: "bg-emerald-500" },
  reconnecting: { label: "Reconnecting", dotClass: "bg-amber-500" },
  disconnected: { label: "Disconnected", dotClass: "bg-red-600" },
  storage_unavailable: { label: "Storage unavailable", dotClass: "bg-red-600" },
  server_error: { label: "Server error", dotClass: "bg-red-600" },
};

export function AppShell({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const heartbeat = useHeartbeat();
  const [drawerOpen, setDrawerOpen] = useState(false);

  const visibleNav = NAV_ITEMS.filter((item) => !item.adminOnly || user?.role === "admin");
  const statusInfo = STATUS_META[heartbeat.status];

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
              `flex items-center gap-2.5 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? "bg-blue-50 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300"
                  : "text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              }`
            }
          >
            <Icon className="h-4 w-4 shrink-0" />
            <span>{item.label}</span>
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      {/* Desktop Sidebar */}
      <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-200 bg-white lg:flex dark:border-slate-800 dark:bg-slate-900">
        <div className="flex h-14 items-center border-b border-slate-200 px-4 dark:border-slate-800">
          <span className="text-base font-semibold tracking-tight text-slate-900 dark:text-slate-100">
            CrownCloud
          </span>
        </div>
        <div className="flex-1 overflow-y-auto">{renderNavLinks()}</div>
        <div className="border-t border-slate-200 p-3 text-xs text-slate-600 dark:border-slate-800 dark:text-slate-400">
          <p className="truncate font-medium text-slate-800 dark:text-slate-200">{user?.email}</p>
          <p className="mt-0.5 uppercase">
            {user?.role} · {user?.capability_mask}
          </p>
        </div>
      </aside>

      {/* Mobile / Tablet Responsive Drawer */}
      {drawerOpen && (
        <div
          className="fixed inset-0 z-50 flex bg-slate-950/60 lg:hidden"
          role="presentation"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setDrawerOpen(false);
          }}
        >
          <aside
            aria-label="Mobile navigation drawer"
            className="flex w-64 flex-col bg-white shadow-xl dark:bg-slate-900"
          >
            <div className="flex h-14 items-center justify-between border-b border-slate-200 px-4 dark:border-slate-800">
              <span className="text-base font-semibold text-slate-900 dark:text-slate-100">CrownCloud</span>
              <button
                type="button"
                onClick={() => setDrawerOpen(false)}
                aria-label="Close navigation menu"
                className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto">{renderNavLinks(() => setDrawerOpen(false))}</div>
          </aside>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              aria-label="Open navigation menu"
              className="rounded-md p-1.5 text-slate-700 hover:bg-slate-100 lg:hidden dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <Menu className="h-5 w-5" />
            </button>
            <span className="text-sm font-semibold text-slate-900 lg:hidden dark:text-slate-100">CrownCloud</span>
          </div>

          <div className="flex items-center gap-2 sm:gap-3">
            <button
              type="button"
              onClick={heartbeat.pollNow}
              title={
                heartbeat.lastReceivedAt
                  ? `Last heartbeat: ${new Date(heartbeat.lastReceivedAt).toLocaleTimeString()}`
                  : "Check server status"
              }
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <span className={`h-2 w-2 rounded-full ${statusInfo.dotClass}`} aria-hidden="true" />
              <span>{statusInfo.label}</span>
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              className="rounded-md border border-slate-200 p-1.5 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            <button
              type="button"
              onClick={() => void logout()}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-6xl flex-1 space-y-4 p-4 sm:p-6">
          <StaleNotice visible={heartbeat.stale} />
          {children}
        </main>
      </div>

      <TransferQueuePanel />
      <ReauthDialog />
    </div>
  );
}
