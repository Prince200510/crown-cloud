import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Clock,
  File as FileIcon,
  Folder,
  LayoutDashboard,
  Moon,
  Search,
  Server,
  Settings,
  Sun,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { NodeSummary } from "../api/types";
import { useAuth } from "../app/AuthContext";
import { formatBytes } from "../app/format";
import { useTheme } from "../app/ThemeContext";
import { PreviewModal } from "../features/files/PreviewModal";

interface PaletteCommand {
  id: string;
  label: string;
  subtitle: string;
  kind: "nav" | "action" | "node";
  node?: NodeSummary;
  run: () => void;
}

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const { user } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [queryText, setQueryText] = useState("");
  const [debounced, setDebounced] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [previewNode, setPreviewNode] = useState<NodeSummary | null>(null);

  useEffect(() => {
    const id = window.setTimeout(() => setDebounced(queryText.trim()), 180);
    return () => window.clearTimeout(id);
  }, [queryText]);

  useEffect(() => {
    if (open) {
      setQueryText("");
      setDebounced("");
      setActiveIndex(0);
    }
  }, [open]);

  const searchQuery = useQuery({
    queryKey: ["palette-search", debounced],
    queryFn: () => api.listNodes({ q: debounced, limit: 12 }),
    enabled: open && debounced.length >= 2 && user?.capability_mask !== "W",
  });

  const staticCommands = useMemo<PaletteCommand[]>(() => {
    const list: PaletteCommand[] = [
      {
        id: "nav-files",
        label: "Open My Files",
        subtitle: "Browse your live drive",
        kind: "nav",
        run: () => navigate("/files"),
      },
      {
        id: "nav-dashboard",
        label: "Go to Dashboard",
        subtitle: "Mission control & storage overview",
        kind: "nav",
        run: () => navigate("/dashboard"),
      },
      {
        id: "nav-recent",
        label: "Recent Files",
        subtitle: "Recently modified files",
        kind: "nav",
        run: () => navigate("/recent"),
      },
      {
        id: "nav-trash",
        label: "Open Trash",
        subtitle: "Recover or permanently purge items",
        kind: "nav",
        run: () => navigate("/trash"),
      },
      {
        id: "nav-settings",
        label: "Settings & Security",
        subtitle: "Theme, 2FA, password & shares",
        kind: "nav",
        run: () => navigate("/settings"),
      },
      {
        id: "act-theme",
        label: theme === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode",
        subtitle: "Toggle interface appearance",
        kind: "action",
        run: () => toggleTheme(),
      },
    ];
    if (user?.role === "admin") {
      list.splice(2, 0, {
        id: "nav-monitor",
        label: "Server Monitor",
        subtitle: "Live CPU, RAM, network, services & logs",
        kind: "nav",
        run: () => navigate("/settings#monitoring"),
      });
      list.push({
        id: "nav-users",
        label: "User Management",
        subtitle: "Accounts, grants & active sessions",
        kind: "nav",
        run: () => navigate("/users"),
      });
    }
    return list;
  }, [navigate, theme, toggleTheme, user?.role]);

  const items = useMemo<PaletteCommand[]>(() => {
    const q = queryText.trim().toLowerCase();
    const matchedStatic = q
      ? staticCommands.filter(
          (c) => c.label.toLowerCase().includes(q) || c.subtitle.toLowerCase().includes(q),
        )
      : staticCommands;

    const nodeCommands: PaletteCommand[] = (searchQuery.data?.items ?? []).map((node) => ({
      id: `node-${node.id}`,
      label: node.name,
      subtitle: node.kind === "folder" ? "Folder on drive" : `File · ${formatBytes(node.byte_count)}`,
      kind: "node",
      node,
      run: () => {
        if (node.kind === "folder") {
          navigate(`/files?folder=${encodeURIComponent(node.id)}`);
        } else {
          setPreviewNode(node);
        }
      },
    }));

    return [...nodeCommands, ...matchedStatic];
  }, [queryText, searchQuery.data?.items, staticCommands, navigate]);

  useEffect(() => {
    setActiveIndex(0);
  }, [items.length, debounced]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        setActiveIndex((i) => (items.length > 0 ? (i + 1) % items.length : 0));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActiveIndex((i) => (items.length > 0 ? (i - 1 + items.length) % items.length : 0));
      } else if (e.key === "Enter" && items[activeIndex]) {
        e.preventDefault();
        const chosen = items[activeIndex];
        onClose();
        chosen.run();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, items, activeIndex, onClose]);

  const renderIcon = (cmd: PaletteCommand) => {
    if (cmd.kind === "node") {
      return cmd.node?.kind === "folder" ? (
        <Folder className="h-4 w-4 text-blue-600 dark:text-blue-400" />
      ) : (
        <FileIcon className="h-4 w-4 text-slate-500 dark:text-slate-400" />
      );
    }
    if (cmd.id === "nav-dashboard") return <LayoutDashboard className="h-4 w-4 text-blue-600 dark:text-blue-400" />;
    if (cmd.id === "nav-files") return <Folder className="h-4 w-4 text-blue-600 dark:text-blue-400" />;
    if (cmd.id === "nav-monitor") return <Server className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />;
    if (cmd.id === "nav-recent") return <Clock className="h-4 w-4 text-sky-600 dark:text-sky-400" />;
    if (cmd.id === "nav-trash") return <Trash2 className="h-4 w-4 text-rose-500" />;
    if (cmd.id === "nav-users") return <Users className="h-4 w-4 text-blue-600 dark:text-blue-400" />;
    if (cmd.id === "nav-settings") return <Settings className="h-4 w-4 text-slate-500" />;
    return theme === "dark" ? <Sun className="h-4 w-4 text-amber-500" /> : <Moon className="h-4 w-4 text-blue-600" />;
  };

  return (
    <>
      {open &&
        createPortal(
          <div
            className="fixed inset-0 z-50 flex items-start justify-center bg-slate-950/60 p-4 pt-[12vh] backdrop-blur-md"
            role="presentation"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) onClose();
            }}
          >
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Quick command palette"
              className="cc-surface cc-animate-scale w-full max-w-xl overflow-hidden rounded-2xl shadow-2xl"
            >
              <div className="flex items-center gap-3 border-b border-slate-200/80 px-4 py-3.5 dark:border-white/[0.08]">
                <Search className="h-4 w-4 shrink-0 text-slate-400" />
                <input
                  type="text"
                  autoFocus
                  value={queryText}
                  onChange={(e) => setQueryText(e.target.value)}
                  placeholder="Search any file or folder, or jump to a page..."
                  className="w-full bg-transparent text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none dark:text-white dark:placeholder:text-slate-500"
                />
                <button
                  type="button"
                  onClick={onClose}
                  aria-label="Close command palette"
                  className="cursor-pointer rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-white/10 dark:hover:text-white"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="max-h-80 overflow-y-auto p-2">
                {searchQuery.isFetching && debounced.length >= 2 && (
                  <p className="px-3 py-2 text-xs text-slate-500 dark:text-slate-400">Searching drive...</p>
                )}
                {items.length === 0 ? (
                  <p className="px-3 py-8 text-center text-xs text-slate-500 dark:text-slate-400">
                    No matching files or commands.
                  </p>
                ) : (
                  <ul className="space-y-0.5">
                    {items.map((cmd, idx) => (
                      <li key={cmd.id}>
                        <button
                          type="button"
                          onMouseEnter={() => setActiveIndex(idx)}
                          onClick={() => {
                            onClose();
                            cmd.run();
                          }}
                          className={`flex w-full cursor-pointer items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left transition-colors ${
                            idx === activeIndex
                              ? "bg-blue-50 text-blue-700 dark:bg-blue-500/20 dark:text-blue-200"
                              : "text-slate-700 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-white/[0.05]"
                          }`}
                        >
                          <span className="flex min-w-0 items-center gap-3">
                            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-100 dark:bg-white/[0.07]">
                              {renderIcon(cmd)}
                            </span>
                            <span className="min-w-0">
                              <span className="block truncate text-sm font-semibold">{cmd.label}</span>
                              <span className="block truncate text-xs text-slate-500 dark:text-slate-400">
                                {cmd.subtitle}
                              </span>
                            </span>
                          </span>
                          <span className="shrink-0 rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-500 dark:bg-white/[0.06] dark:text-slate-400">
                            {cmd.kind === "node" ? cmd.node?.kind : cmd.kind}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="flex items-center justify-between border-t border-slate-200/70 px-4 py-2 text-[11px] text-slate-400 dark:border-white/[0.07]">
                <span>↑↓ Navigate · Enter Open · Esc Close</span>
                <span className="font-mono">Ctrl + K</span>
              </div>
            </div>
          </div>,
          document.body,
        )}

      <PreviewModal node={previewNode} onClose={() => setPreviewNode(null)} />
    </>
  );
}
