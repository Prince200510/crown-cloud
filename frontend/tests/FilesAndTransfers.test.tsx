import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
import * as transferRunner from "../src/api/transfers";
import type { UserProfile } from "../src/api/types";

const SESSION = {
  id: "sess-files",
  idle_expires_at: "2026-12-25T15:00:00.000000Z",
  absolute_expires_at: "2026-12-25T23:00:00.000000Z",
  reauth_valid_until: "2026-12-25T14:35:00.000000Z",
};

function renderWithUser(user: UserProfile, route: string) {
  vi.spyOn(api, "me").mockResolvedValue({ user, session: SESSION });
  vi.spyOn(api, "csrf").mockResolvedValue({ csrf_token: "c".repeat(64) });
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

describe("Files explorer, sorting/search/breadcrumbs, dialogs, blind dropbox, and transfer queue", () => {
  it("opens personal root, displays breadcrumbs, sorts, searches, opens accessible dialogs, and shows XHR upload progress/cancel", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "listRoots").mockResolvedValue({
      personal: [{ id: "root-1", name: "Alice", entry_type: "personal", effective_mask: "RW" }],
      shared: [],
    });
    const listNodesSpy = vi.spyOn(api, "listNodes").mockResolvedValue({
      breadcrumbs: [{ id: "root-1", name: "Alice" }],
      items: [
        {
          id: "file-1",
          parent_id: "root-1",
          kind: "file",
          name: "budget.pdf",
          revision: 2,
          effective_mask: "RW",
          byte_count: 4096,
          detected_mime: "application/pdf",
          created_at: "2026-12-25T10:00:00.000000Z",
          modified_at: "2026-12-25T11:00:00.000000Z",
        },
      ],
      next_cursor: null,
    });
    const renameSpy = vi.spyOn(api, "renameNode").mockResolvedValue({
      id: "file-1",
      parent_id: "root-1",
      kind: "file",
      name: "budget-final.pdf",
      revision: 3,
      effective_mask: "RW",
      byte_count: 4096,
      detected_mime: "application/pdf",
      created_at: "2026-12-25T10:00:00.000000Z",
      modified_at: "2026-12-25T12:00:00.000000Z",
    });

    const cancelFn = vi.fn();
    vi.spyOn(transferRunner, "startChunkedUpload").mockImplementation(({ file, onUpdate }) => {
      onUpdate({
        uploadId: "up-1",
        uploadedBytes: Math.floor(file.size / 2),
        totalBytes: file.size,
        phase: "uploading",
        reservedName: file.name,
      });
      return { cancel: cancelFn };
    });

    renderWithUser(
      {
        id: "u-rw",
        email: "alice@crown.test",
        role: "user",
        capability_mask: "RW",
        totp_enabled: false,
        must_change: false,
      },
      "/files",
    );

    // Open personal root
    await user.click(await screen.findByRole("button", { name: "Open" }));
    expect(await screen.findByText("budget.pdf")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Alice");

    // Sort & Search trigger API calls with parameters
    await user.selectOptions(screen.getByLabelText("Sort items"), "size_desc");
    await waitFor(() => expect(listNodesSpy).toHaveBeenCalledWith(expect.objectContaining({ sort: "size_desc" })));

    await user.type(screen.getByLabelText("Search files in folder"), "budget");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(listNodesSpy).toHaveBeenCalledWith(expect.objectContaining({ q: "budget" })));

    // Accessible Rename dialog sends If-Match revision=2
    await user.click(screen.getByRole("button", { name: "Rename budget.pdf" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();
    const renameInput = screen.getByLabelText("New name");
    await user.clear(renameInput);
    await user.type(renameInput, "budget-final.pdf");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(renameSpy).toHaveBeenCalledWith("file-1", 2, { name: "budget-final.pdf" }));

    // Keyboard file upload input triggers transfer queue with live progress & cancel
    const fileInput = screen.getByLabelText("Choose files to upload");
    const testFile = new File(["hello-world-bytes"], "notes.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [testFile] } });

    expect(await screen.findByText("notes.txt")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel notes.txt" }));
    expect(cancelFn).toHaveBeenCalled();
  });

  it("renders blind upload-only dropbox for W-only root without calling GET /nodes", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "listRoots").mockResolvedValue({
      personal: [],
      shared: [{ id: "drop-1", name: "Client Drop", entry_type: "shared", effective_mask: "W" }],
    });
    const listNodesSpy = vi.spyOn(api, "listNodes");
    vi.spyOn(api, "createFolder").mockResolvedValue({
      id: "opaque-1",
      parent_id: "drop-1",
      kind: "folder",
      name: "Invoices-a1b2c3d4",
      blind_submission: true,
      revision: null,
      created_at: "2026-12-25T12:00:00.000000Z",
    });

    renderWithUser(
      {
        id: "u-w",
        email: "uploader@crown.test",
        role: "user",
        capability_mask: "W",
        totp_enabled: false,
        must_change: false,
      },
      "/shared",
    );

    await user.click(await screen.findByRole("button", { name: "Open" }));
    expect(await screen.findByText(/Blind Upload Destination: Client Drop/i)).toBeInTheDocument();
    expect(listNodesSpy).not.toHaveBeenCalled();

    // Create blind subfolder handle
    await user.click(screen.getByRole("button", { name: "Create Subfolder Handle" }));
    await user.type(screen.getByLabelText("Folder name"), "Invoices");
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("Invoices-a1b2c3d4")).toBeInTheDocument();
  });
});
