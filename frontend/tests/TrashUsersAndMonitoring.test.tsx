import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes, createQueryClient } from "../src/app/App";
import { AuthProvider } from "../src/app/AuthContext";
import { HeartbeatProvider } from "../src/app/HeartbeatContext";
import { ThemeProvider } from "../src/app/ThemeContext";
import { TransferProvider } from "../src/app/TransferContext";
import { ApiError, api } from "../src/api/client";

const SESSION = {
  id: "sess-admin",
  idle_expires_at: "2026-12-25T15:00:00.000000Z",
  absolute_expires_at: "2026-12-25T23:00:00.000000Z",
  reauth_valid_until: "2026-12-25T14:35:00.000000Z",
};

function renderAdmin(route: string) {
  vi.spyOn(api, "me").mockResolvedValue({
    user: {
      id: "u-admin",
      email: "admin@crown.test",
      role: "admin",
      capability_mask: "RW",
      totp_enabled: false,
      must_change: false,
    },
    session: SESSION,
  });
  vi.spyOn(api, "csrf").mockResolvedValue({ csrf_token: "d".repeat(64) });
  const qc = createQueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <ThemeProvider>
        <AuthProvider>
          <HeartbeatProvider>
            <TransferProvider>
              <MemoryRouter initialEntries={[route]}>
                <AppRoutes />
              </MemoryRouter>
            </TransferProvider>
          </HeartbeatProvider>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

describe("Trash restore/purge, Heartbeat outage state, and Admin Server Monitoring", () => {
  it("shows Storage unavailable badge on heartbeat 503 storage_unavailable and renders Server Monitoring in Settings", async () => {
    vi.spyOn(api, "heartbeat").mockRejectedValue(
      new ApiError({ status: 503, code: "storage_unavailable", detail: "Storage offline" }),
    );
    vi.spyOn(api, "adminDevice").mockResolvedValue({
      sampled_at: "2026-12-25T14:30:00.000000Z",
      hostname: "HOME-PC",
      os_version: "Windows 11",
      cpu_percent: 12.5,
      memory_total_bytes: 16 * 1024 ** 3,
      memory_used_bytes: 6 * 1024 ** 3,
      boot_time: "2026-12-25T08:00:00.000000Z",
      machine_net_bytes_sent: 100000,
      machine_net_bytes_recv: 200000,
      app_bytes_sent: 4096,
      app_bytes_received: 8192,
      service_status: "running",
      tunnel_ready: true,
      smart_status: null,
      sqlite_version: "3.53.1",
      wal_size_bytes: 32768,
    });
    vi.spyOn(api, "adminBackups").mockResolvedValue({
      last_verified_at: "2026-12-25T02:00:00.000000Z",
      backup_age_seconds: 7200,
      items: [
        {
          run_id: "bak-1",
          retention_tier: "daily",
          status: "verified",
          snapshot_id: "20261225T020000Z-abc",
          object_count: 42,
          total_bytes: 1024 * 1024,
          sqlite_integrity_ok: true,
          sqlite_fk_ok: true,
          manifest_verified: true,
          started_at: "2026-12-25T02:00:00.000000Z",
          completed_at: "2026-12-25T02:01:00.000000Z",
          error_code: null,
        },
      ],
      next_cursor: null,
    });
    vi.spyOn(api, "adminJobs").mockResolvedValue({
      needs_review_count: 1,
      items: [],
      next_cursor: null,
    });

    renderAdmin("/settings");

    expect(await screen.findByText("Storage unavailable")).toBeInTheDocument();
    expect(await screen.findByText("HOME-PC")).toBeInTheDocument();
    expect(screen.getByText(/SQLite 3.53.1/)).toBeInTheDocument();
    expect(screen.getByText("20261225T020000Z-abc")).toBeInTheDocument();
    expect(screen.getByText("1 needs admin review")).toBeInTheDocument();
  });

  it("requires exact confirm_name before admin permanent purge in Trash", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "heartbeat").mockResolvedValue({
      status: "connected",
      server_time: "2026-12-25T14:30:00.000000Z",
      state_db: "ok",
      objects_volume: "ok",
      idle_expires_at: SESSION.idle_expires_at,
    });
    vi.spyOn(api, "listTrash").mockResolvedValue({
      items: [
        {
          id: "tr-1",
          parent_id: "root-1",
          kind: "folder",
          name: "OldArchive",
          byte_count: null,
          trashed_at: "2026-12-25T10:00:00.000000Z",
          trashed_by_id: "u-admin",
          nested_grants_count: 2,
        },
      ],
      next_cursor: null,
    });
    const purgeSpy = vi.spyOn(api, "purgeTrash").mockResolvedValue({
      job_run_id: "job-1",
      node_id: "tr-1",
      status: "queued",
    });

    renderAdmin("/trash");

    expect(await screen.findByText("OldArchive")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Purge" }));

    const confirmBtn = screen.getByRole("button", { name: "Permanently Purge" });
    expect(confirmBtn).toBeDisabled();

    await user.type(screen.getByLabelText(/Type "OldArchive" to confirm/i), "OldArchive");
    expect(confirmBtn).toBeEnabled();
    await user.click(confirmBtn);
    await waitFor(() => expect(purgeSpy).toHaveBeenCalledWith("tr-1", { confirm_name: "OldArchive" }));
  });
});
