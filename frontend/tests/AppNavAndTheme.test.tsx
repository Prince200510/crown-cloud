import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes, createQueryClient } from "../src/app/App";
import { AuthProvider } from "../src/app/AuthContext";
import { HeartbeatProvider } from "../src/app/HeartbeatContext";
import { ThemeProvider } from "../src/app/ThemeContext";
import { TransferProvider } from "../src/app/TransferContext";
import { api } from "../src/api/client";
import type { DashboardResponse, UserProfile } from "../src/api/types";

const SESSION = {
  id: "sess-1",
  idle_expires_at: "2026-12-25T15:00:00.000000Z",
  absolute_expires_at: "2026-12-25T23:00:00.000000Z",
  reauth_valid_until: "2026-12-25T14:35:00.000000Z",
};

const DASHBOARD_STUB: DashboardResponse = {
  storage: {
    physical: null,
    logical_used_bytes: 2048,
    pending_reserved_bytes: 0,
    quota_bytes: 1024 * 1024,
    accessible_file_count: 1,
    accessible_folder_count: 1,
  },
  recent_files: [],
  recent_activity: [],
  active_uploads: [],
};

function renderAuthed(user: UserProfile, initialRoute = "/dashboard") {
  vi.spyOn(api, "me").mockResolvedValue({ user, session: SESSION });
  vi.spyOn(api, "csrf").mockResolvedValue({ csrf_token: "a".repeat(64) });
  vi.spyOn(api, "dashboard").mockResolvedValue(DASHBOARD_STUB);
  vi.spyOn(api, "heartbeat").mockResolvedValue({
    status: "connected",
    server_time: "2026-12-25T14:30:00.000000Z",
    state_db: "ok",
    objects_volume: "ok",
    idle_expires_at: SESSION.idle_expires_at,
  });

  const qc = createQueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <ThemeProvider>
        <AuthProvider>
          <HeartbeatProvider>
            <TransferProvider>
              <MemoryRouter initialEntries={[initialRoute]}>
                <AppRoutes />
              </MemoryRouter>
            </TransferProvider>
          </HeartbeatProvider>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

describe("Navigation order, role visibility, mobile drawer, and theme persistence", () => {
  it("renders all 7 nav items in exact order for admin accounts", async () => {
    renderAuthed({
      id: "u-admin",
      email: "admin@crown.test",
      role: "admin",
      capability_mask: "RW",
      totp_enabled: false,
      must_change: false,
    });

    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    const links = within(nav).getAllByRole("link").map((el) => el.textContent?.trim());
    expect(links).toEqual([
      "Dashboard",
      "My Files",
      "Shared Folders",
      "Recent Files",
      "Trash",
      "User Management",
      "Settings",
    ]);
    // Server Monitoring shortcut appears on Dashboard for admin
    expect(await screen.findByRole("link", { name: /Server Monitoring/i })).toBeInTheDocument();
  });

  it("hides User Management and Server Monitoring shortcut for regular accounts", async () => {
    renderAuthed({
      id: "u-rw",
      email: "editor@crown.test",
      role: "user",
      capability_mask: "RW",
      totp_enabled: false,
      must_change: false,
    });

    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    const links = within(nav).getAllByRole("link").map((el) => el.textContent?.trim());
    expect(links).toEqual([
      "Dashboard",
      "My Files",
      "Shared Folders",
      "Recent Files",
      "Trash",
      "Settings",
    ]);
    expect(screen.queryByRole("link", { name: /User Management/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Server Monitoring/i })).not.toBeInTheDocument();
  });

  it("supports responsive mobile drawer across phone/tablet/desktop viewports and stores ONLY theme in localStorage", async () => {
    const user = userEvent.setup();
    renderAuthed({
      id: "u-admin",
      email: "admin@crown.test",
      role: "admin",
      capability_mask: "RW",
      totp_enabled: false,
      must_change: false,
    });

    await screen.findByRole("heading", { name: "Dashboard" });

    // Check phone (360px), tablet (768px), desktop (1440px)
    for (const width of [360, 768, 1440]) {
      window.innerWidth = width;
      window.dispatchEvent(new Event("resize"));
      expect(screen.getByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    }

    // Open mobile navigation drawer & close it
    await user.click(screen.getByRole("button", { name: "Open navigation menu" }));
    const drawer = screen.getByLabelText("Mobile navigation drawer");
    expect(drawer).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close navigation menu" }));
    expect(screen.queryByLabelText("Mobile navigation drawer")).not.toBeInTheDocument();

    // Toggle dark theme & verify ONLY cc-theme exists in localStorage (zero tokens!)
    await user.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(Object.keys(window.localStorage)).toEqual(["cc-theme"]);
    expect(window.localStorage.getItem("cc-theme")).toBe("dark");
    expect(window.sessionStorage.length).toBe(0);
  });
});
