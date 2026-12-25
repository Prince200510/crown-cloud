import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import QRCode from "qrcode";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes, createQueryClient } from "../src/app/App";
import { AuthProvider } from "../src/app/AuthContext";
import { HeartbeatProvider } from "../src/app/HeartbeatContext";
import { ThemeProvider } from "../src/app/ThemeContext";
import { TransferProvider } from "../src/app/TransferContext";
import { ApiError, api } from "../src/api/client";

const SESSION = {
  id: "sess-auth",
  idle_expires_at: "2026-12-25T15:00:00.000000Z",
  absolute_expires_at: "2026-12-25T23:00:00.000000Z",
  reauth_valid_until: "2026-12-25T14:35:00.000000Z",
};

function renderApp(initialRoute = "/login") {
  const qc = createQueryClient();
  const res = render(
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
  return { ...res, qc };
}

describe("Multi-step authentication, logout cache wipe, and local MFA QR setup", () => {
  it("completes login -> TOTP verify -> mandatory password change -> dashboard, then clears cache on logout", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "me").mockRejectedValue(new ApiError({ status: 401, code: "unauth", detail: "Not signed in" }));
    vi.spyOn(api, "csrf").mockRejectedValue(new ApiError({ status: 401, code: "unauth", detail: "Not signed in" }));
    vi.spyOn(api, "heartbeat").mockResolvedValue({
      status: "connected",
      server_time: "2026-12-25T14:30:00.000000Z",
      state_db: "ok",
      objects_volume: "ok",
      idle_expires_at: SESSION.idle_expires_at,
    });
    vi.spyOn(api, "dashboard").mockResolvedValue({
      storage: {
        physical: null,
        logical_used_bytes: 0,
        pending_reserved_bytes: 0,
        quota_bytes: null,
        accessible_file_count: 0,
        accessible_folder_count: 0,
      },
      recent_files: [],
      recent_activity: [],
      active_uploads: [],
    });

    vi.spyOn(api, "login").mockResolvedValue({
      status: "challenge_required",
      next_step: "totp_verify",
      csrf_token: "1".repeat(64),
      expires_at: "2026-12-25T14:35:00.000000Z",
    });
    vi.spyOn(api, "verifyChallenge").mockResolvedValue({
      status: "challenge_required",
      next_step: "password_change",
      csrf_token: "2".repeat(64),
      expires_at: "2026-12-25T14:35:00.000000Z",
    });
    vi.spyOn(api, "changePassword").mockResolvedValue({
      status: "authenticated",
      csrf_token: "3".repeat(64),
      user: {
        id: "u-1",
        email: "alice@crown.test",
        role: "user",
        capability_mask: "RW",
        totp_enabled: true,
        must_change: false,
      },
      session: SESSION,
    });
    vi.spyOn(api, "logout").mockResolvedValue(undefined);

    const { qc } = renderApp("/login");

    await user.type(await screen.findByLabelText("Email"), "alice@crown.test");
    await user.type(screen.getByLabelText("Password"), "initial-passphrase-1234");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Two-factor verification")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Verification code"), "482913");
    await user.click(screen.getByRole("button", { name: "Verify" }));

    expect(await screen.findByText("Change password required")).toBeInTheDocument();
    await user.type(screen.getByLabelText("New passphrase"), "brand-new-unique-passphrase-99");
    await user.type(screen.getByLabelText("Confirm passphrase"), "brand-new-unique-passphrase-99");
    await user.click(screen.getByRole("button", { name: "Update password and sign in" }));

    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    expect(window.localStorage.length).toBe(1); // Only cc-theme, zero auth tokens!

    const clearSpy = vi.spyOn(qc, "clear");
    await user.click(screen.getByRole("button", { name: /Sign out/i }));
    await waitFor(() => expect(clearSpy).toHaveBeenCalled());
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("renders local TOTP QR data URL and one-time recovery codes in Settings without external services", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "me").mockResolvedValue({
      user: {
        id: "u-1",
        email: "alice@crown.test",
        role: "user",
        capability_mask: "RW",
        totp_enabled: false,
        must_change: false,
      },
      session: SESSION,
    });
    vi.spyOn(api, "csrf").mockResolvedValue({ csrf_token: "b".repeat(64) });
    vi.spyOn(api, "heartbeat").mockResolvedValue({
      status: "connected",
      server_time: "2026-12-25T14:30:00.000000Z",
      state_db: "ok",
      objects_volume: "ok",
      idle_expires_at: SESSION.idle_expires_at,
    });
    vi.spyOn(QRCode, "toDataURL").mockResolvedValue("data:image/png;base64,LOCALQRDATA" as never);
    vi.spyOn(api, "totpEnroll").mockResolvedValue({
      factor_id: "fac-1",
      otpauth_uri: "otpauth://totp/CrownCloud:alice@crown.test?secret=JBSWY3DPEHPK3PXP",
      secret_base32: "JBSWY3DPEHPK3PXP",
      digits: 6,
      period_seconds: 30,
      algorithm: "SHA1",
    });
    vi.spyOn(api, "totpConfirm").mockResolvedValue({
      totp_enabled: true,
      recovery_codes: ["A1B2-C3D4-E5F6-G7H8", "J9K2-M3N4-P5Q6-R7S8"],
    });

    renderApp("/settings");

    await user.click(await screen.findByRole("button", { name: "Set up authenticator" }));
    const qrImg = await screen.findByAltText("Local TOTP authenticator QR code");
    expect(qrImg).toHaveAttribute("src", "data:image/png;base64,LOCALQRDATA");
    expect(screen.getByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument();

    await user.type(screen.getByLabelText("6-digit confirmation code"), "518294");
    await user.click(screen.getByRole("button", { name: "Confirm & activate" }));

    expect(await screen.findByText("A1B2-C3D4-E5F6-G7H8")).toBeInTheDocument();
    expect(screen.getByText("J9K2-M3N4-P5Q6-R7S8")).toBeInTheDocument();
  });
});
