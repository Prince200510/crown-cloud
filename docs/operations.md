# CrownCloud Windows Operations & Boot-Autostart Guide

This guide covers running CrownCloud on a single Windows home PC with **automatic startup on Windows boot (before interactive sign-in)**, **single-origin HTTPS via Tailscale Serve/Funnel + Caddy**, least-privilege Windows virtual service accounts, and strict directory isolation.

---

## 1. Directory Layout (All Under Your Project Root, e.g. `D:\crown-cloud`)

Keep runtime `config\`, `data\`, `logs\`, and `tools\` strictly outside `data\` and excluded from Git (already configured in `.gitignore`):

```text
<BaseDir>\                  (example: D:\crown-cloud)
├── backend\                FastAPI app + .venv (Python 3.13.18 / SQLite >= 3.51.3)
├── frontend\               React SPA source + built dist\
├── ops\windows\            Preflight, build, boot-service, backup, restore scripts
├── config\                 [Gitignored] Read-Only for services:
│   ├── crowncloud.env      Production environment config (CC_ENV_FILE)
│   ├── keyring.json        Versioned AEAD + CSRF keys (API service Read-Only; NEVER in Git)
│   └── Caddyfile           Rendered single-origin reverse-proxy config
├── data\                   [Gitignored] CC_STORAGE_ROOT (API service Read/Write ONLY):
│   ├── state\              crowncloud.db (+ -wal / -shm) & sentinel.json
│   ├── staging\            Per-upload .part files & quarantine\
│   └── objects\            Immutable sharded file blobs & objects sentinel
├── logs\                   [Gitignored] Rotating backend JSONL, WinSW, and Caddy logs
└── tools\                  [Gitignored] Verified WinSW-x64.exe, service wrappers, optional caddy.exe
```

> **Security boundary:** Never place `Caddyfile`, `crowncloud.env`, or `keyring.json` inside `data\`. Keeping `config\` as a sibling ensures `NT SERVICE\CrownCloudCaddy` has **zero permissions** inside `data\` or on `keyring.json`, and `NT SERVICE\CrownCloud` cannot modify its own config.

---

## 2. Single-Origin Architecture (Why Tailscale Points to Caddy, Not FastAPI Directly)

The FastAPI backend (`127.0.0.1:8765`) intentionally serves **only `/api/v1/*`** — it does not serve `/` HTML, Swagger, or public docs. If Tailscale points directly to port `8765`, opening `https://<your-pc>.<your-tailnet>.ts.net/` returns `404 Not Found`.

Instead, run **Caddy** on loopback `127.0.0.1:8080` and point Tailscale to port `8080`:

```text
Browser  ──HTTPS──►  Tailscale (https://<host>.<tailnet>.ts.net)
                         │
                         ▼ (loopback HTTP only)
                     Caddy (127.0.0.1:8080)  [Service: CrownCloudCaddy]
                       ├── /api/*  ──► FastAPI/Uvicorn (127.0.0.1:8765)  [Service: CrownCloud]
                       └── /*      ──► frontend\dist\ (SPA index.html fallback)
```

Because both UI and API share the exact same HTTPS origin:
- `__Host-cc` (`Secure; HttpOnly; Path=/; SameSite=Lax`) works seamlessly in all browsers.
- Exact `Origin` and session-bound `X-CSRF-Token` checks stay fully enforced.
- `frontend\dist` builds with `VITE_API_BASE_URL=/api/v1` (relative same-origin path).
- Caddy uses `flush_interval -1` so chunked uploads and multi-GiB range downloads stream without proxy buffering.

---

## 3. Prerequisites (One-Time Setup on Your Windows PC)

1. **Pull latest code & backend venv** (in normal PowerShell inside `D:\crown-cloud`):
   ```powershell
   git pull origin main
   cd backend
   # Optional: keep managed Python inside D:\crown-cloud\tools\python so nothing lives under C:\Users
   # $env:UV_PYTHON_INSTALL_DIR = "D:\crown-cloud\tools\python"
   uv sync
   cd ..
   ```
2. **Install Caddy** (either via winget or copy `caddy.exe` to `D:\crown-cloud\tools\caddy.exe`):
   ```powershell
   winget install CaddyServer.Caddy
   ```
3. **Download verified WinSW** (`WinSW-x64.exe` from official GitHub releases `https://github.com/winsw/winsw/releases`):
   - Verify its SHA-256 checksum against the release checksums.
   - Save it to `D:\crown-cloud\tools\WinSW-x64.exe`.
4. **Disable Windows Defender cloud sample submission** (keeps private uploaded files strictly local during offline malware scans — run in Admin PowerShell):
   ```powershell
   Set-MpPreference -MAPSReporting Disabled -SubmitSamplesConsent NeverSend
   ```

---

## 4. Stage 10 — Read-Only Host Preflight

Run before installing services (makes **zero** changes to your PC):

```powershell
.\ops\windows\preflight.ps1 -PublicOrigin "https://<your-pc>.<your-tailnet>.ts.net"
# If you have a separate physical backup drive (e.g. E:\CrownBackup):
.\ops\windows\preflight.ps1 -PublicOrigin "https://<your-pc>.<your-tailnet>.ts.net" -BackupRoot "E:\CrownBackup"
```

Resolve any `[FAIL]` items (such as outdated SQLite `< 3.51.3`, non-NTFS volume, or same-disk backup partition).

---

## 5. Stage 11 — Install Boot-Autostart Services & Connect Frontend UI

Run in an **Elevated (Administrator) PowerShell** from `D:\crown-cloud`:

```powershell
# Option A (Recommended — Private Tailnet ONLY: devices logged into your Tailscale account):
.\ops\windows\install-services.ps1 `
  -PublicOrigin "https://<your-pc>.<your-tailnet>.ts.net" `
  -ExposureMode serve

# Option B (Public HTTPS via Tailscale Funnel — reachable from any browser/phone without Tailscale client):
.\ops\windows\install-services.ps1 `
  -PublicOrigin "https://<your-pc>.<your-tailnet>.ts.net" `
  -ExposureMode funnel
```

What `install-services.ps1` does automatically (and idempotently):
1. Builds `frontend\dist` with `VITE_API_BASE_URL=/api/v1`.
2. Creates `config\crowncloud.env` (auto-detecting NTFS Volume GUID, Defender CLI path, and preserving any existing `keyring.json`).
3. Initializes `data\` (`init-store`) if empty, or validates an existing store (`check-store`).
4. Renders & validates `config\Caddyfile`.
5. Installs two **Automatic (Delayed)** Windows services via WinSW:
   - `CrownCloud` (`NT SERVICE\CrownCloud`) — single-worker Uvicorn on `127.0.0.1:8765`
   - `CrownCloudCaddy` (`NT SERVICE\CrownCloudCaddy`) — Caddy on `127.0.0.1:8080` + loopback readiness on `127.0.0.1:20241`
6. Applies least-privilege NTFS ACLs (`CrownCloudCaddy` gets **zero** access to `data\` or `keyring.json`).
7. Disables AC idle sleep (`powercfg /change standby-timeout-ac 0`).
8. Enables `tailscale set --unattended=true` so Tailscale starts **before Windows login**, resets old port-`8765` routes, and maps `https://<your-pc>.<your-tailnet>.ts.net` -> `http://127.0.0.1:8080`.
9. Runs `verify-services.ps1` automatically.

### First-Time Admin Bootstrap (If Account Table Is Empty)

If you have not created your admin account yet, run interactively (hidden password prompt):

```powershell
$env:CC_ENV_FILE = "D:\crown-cloud\config\crowncloud.env"
.\backend\.venv\Scripts\crowncloud-cli.exe bootstrap-admin
```

---

## 6. Headless Boot Without Removing Windows Login Security

- **Keep your Windows login password / PIN enabled.** Never enable auto-logon.
- Both `CrownCloud` and `CrownCloudCaddy` run as Windows Services (`NT SERVICE\...`) with Automatic Delayed startup, and Tailscale runs in **Unattended Mode** (`tailscale set --unattended=true`) — all three start automatically on cold boot **before anyone signs into Windows**.
- **BitLocker:** Ensure your data volume (`D:`) has Auto-Unlock enabled (or no pre-boot interactive PIN blocking headless boot).
- **Network:** Prefer wired Ethernet, or configure Wi-Fi with an all-users auto-connect profile (`netsh wlan set profileparameter name="<SSID>" connectionmode=auto`).
- **Verify cold reboot:** Reboot the PC, do **not** sign in to Windows, wait ~60 seconds, and test `https://<your-pc>.<your-tailnet>.ts.net` from your phone or another machine (or run `.\ops\checks\verify-remote.ps1 -PublicOrigin "https://<your-pc>.<your-tailnet>.ts.net"`).

---

## 7. Updating After `git pull`

Whenever you pull new backend or frontend code on your PC (Admin PowerShell in `D:\crown-cloud`):

```powershell
git pull origin main
cd backend; uv sync; cd ..
.\ops\windows\build-frontend.ps1
Restart-Service CrownCloud, CrownCloudCaddy
.\ops\windows\verify-services.ps1
```

---

## 8. Clean Rollback / Uninstall (Preserves All Data)

```powershell
.\ops\windows\uninstall-services.ps1 -ResetTailscale
```

This removes the Windows services and scheduled backup task while keeping `data\`, `config\`, `logs\`, and backups completely intact.

---

## 9. Quick Troubleshooting

| HTTP / Symptom | Likely Cause & Fix |
|---|---|
| `/` shows `{"detail":"Not Found"}` | Tailscale is still pointing to `8765` instead of Caddy `8080`. Run `tailscale serve reset; tailscale serve --bg http://127.0.0.1:8080`. |
| `401` immediately after login | Browser cookie rejected or `CC_UI_ORIGIN` mismatch. Verify `config\crowncloud.env` has exact `CC_UI_ORIGIN=https://<host>.<tailnet>.ts.net` (no trailing slash) and you are visiting HTTPS. |
| `403 invalid_host` or `403 origin_forbidden` | `CC_API_HOST` / `CC_UI_ORIGIN` in `config\crowncloud.env` or `header_up Host` in `config\Caddyfile` doesn't match the URL in your browser. |
| `502 Bad Gateway` | `CrownCloud` service is stopped or failed startup. Check `logs\services\CrownCloud.err.log` and `logs\backend\crowncloud.jsonl`. |
| `503 storage_unavailable` | Data volume GUID changed, drive unmounted, or Defender/staging unwritable. Run `.\backend\.venv\Scripts\crowncloud-cli.exe check-store`. |
| `507 Insufficient Storage` | Disk free space fell below `CC_MIN_FREE_BYTES` (including active upload reservations). |
| `413 Payload Too Large` | Chunk exceeded `CC_CHUNK_BYTES` (default 8 MiB). |
