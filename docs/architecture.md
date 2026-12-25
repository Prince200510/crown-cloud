# CrownCloud | Architecture & Layout Validation (Stages 1–2)

Status: **Validated for Stage 3 Review** • Baseline: `CrownCloud-Architecture.md` & `CrownCloud-Coding-Prompt.md` • Target: Single Windows home server, single primary NTFS storage volume in v1, independent physical backup disk.

> This document validates Stages 1 and 2 against the current workspace (`P:\react js project\crown-cloud`) without modifying the baseline design documents. No application code, Windows services, or network routes are deployed in Stage 3.

---

## 1. Repository & Host Inventory Findings

Read-only inventory executed from `P:\react js project\crown-cloud`:

| Check | Observed State | Impact / Action |
|---|---|---|
| Workspace contents | Only `CrownCloud-Architecture.md` and `CrownCloud-Coding-Prompt.md` exist. No `.git` directory yet. | Greenfield repo. Preserve both root baseline `.md` files untouched. Initialize `git` and `.gitignore` at Stage 4 start. |
| Git / Node / npm | `git 2.43.0`, `node v22.14.0`, `npm 10.9.2` | Ready for Stage 6 frontend work (pin lockfile in Stage 6). |
| Python / `uv` | `uv 0.13.7`; CPython `3.13.6` (`python.exe`); MSYS2 Python `3.12.11` (`python3.exe`). Note: `py -3` failed in sandboxed registry lookup; `uv` also warned on MSYS2 `mingw_x86_64_ucrt_gnu` interpreters on `PATH`. | Pin explicit CPython Windows interpreter in `uv` during Stage 4; exclude MSYS2 Python from service `PATH`. |
| **SQLite runtime (DEVIATION DEV-01)** | CPython `3.13.6` loads **SQLite `3.50.4`**; MSYS2 `sqlite3.exe` is **`3.50.1`**. | **BLOCKER BEFORE STAGE 4/PROD.** Baseline requires SQLite `>= 3.51.3` (released 2026-03-13, fixing the WAL-reset database corruption bug). Upgrade to a Python runtime shipping SQLite `>= 3.51.3` (or verified backport) before Stage 4 and assert `sqlite3.sqlite_version_info >= (3, 51, 3)` at startup. |
| `cloudflared` | Not installed | Expected; owned by Stages 10–13. |
| Fixed volumes (`DriveInfo`) | `C:\` NTFS (~200.0 GiB total, ~42.0 GiB free); `P:\` NTFS (~256.6 GiB total, ~131.8 GiB free). | CIM queries (`Get-Volume`, `Get-Disk`, `Get-NetAdapter`) were unavailable inside the sandbox (`CimException`). Physical disk separation between `C:\`, `P:\`, and backup target **must** be verified on-host in Stage 10. |
| Power states (`powercfg /a`) | Only **Standby (S0 Low Power Idle) Network Connected** is available; S1/S2/S3/Hibernate/Fast Startup are unavailable. | **DEVIATION DEV-02.** Modern Standby (S0) requires explicit AC sleep disablement (`standby-timeout-ac 0`) and unattended wake/network verification in Stage 10. |

---

## 2. Stage 1 Validation: Trust Boundaries, Provider Limits & Policies

### 2.1 Deployment Topology & Trust Boundaries

```mermaid
flowchart LR
    Browser["User Browser\n(React SPA in Memory)"]
    Vercel["Vercel Static Hosting\nhttps://drive.example.com\n(HTML/JS/CSS only)"]
    CF["Cloudflare Edge Proxy\nhttps://api.example.com/api/v1\n(TLS Termination, Cache Bypass)"]
    Tunnel["cloudflared Service\n(Dedicated Low-Priv Account,\nNo Storage ACLs)"]
    API["FastAPI + Uvicorn (1 Worker)\nhttp://127.0.0.1:8765\n(WinSW Restricted Service Account)"]
    State["NTFS Data Volume\nstate/ (SQLite WAL)\nstaging/ & objects/"]
    Scanner["Local Malware Scanner\n(Offline / Cloud Submit OFF)"]
    Backup["Separate Physical Disk\nVersioned Encrypted Snapshots\n(Independent Backup Identity)"]

    Browser -->|"GET static bundle (HTTPS)"| Vercel
    Browser -->|"XHR/Fetch API + Chunks + Range\n(HTTPS, credentials: include)"| CF
    CF -->|"Named Outbound Tunnel"| Tunnel
    Tunnel -->|"Loopback HTTP only\n127.0.0.1:8765"| API
    API --> State
    API --> Scanner
    State -.->|"Nightly Scheduled Backup\n(Separate Account)"| Backup
```

### 2.2 Vercel Isolation Confirmation
- Vercel hosts **only** compiled static frontend assets (`frontend/dist`) and SPA fallback rewrites to `index.html` with strict response security headers (`Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`).
- **Zero private traffic traverses Vercel**:
  - No Vercel Serverless/Edge API routes.
  - No Vercel proxy rewrites to the home server.
  - No Vercel Analytics, Speed Insights, third-party CDN fonts, external previewers, or Service Worker caches for authenticated responses.
  - Preview deployment URLs (`*.vercel.app`) are **never** added to `CC_UI_ORIGIN` in production.

### 2.3 Provider Trust, Proxy Limits, Cookies & Cache Policy

| Control Area | Verified Policy & Current Limits |
|---|---|
| **Intermediary Trust (Not E2EE)** | Cloudflare terminates visitor TLS and processes plaintext HTTP (including login payloads, cookies, uploads, and downloads) in transit. This provides encrypted transit to the edge + trusted reverse proxy, **not** zero-knowledge end-to-end encryption. |
| **Cloudflare Request Body Limit (413)** | Current Cloudflare HTTP request body limits: **100 MB** (Free & Pro), **200 MB** (Business), **500 MB–5 GB** (Enterprise). CrownCloud defaults `CC_CHUNK_BYTES = 8,388,608` (8 MiB) and hard-caps `CC_CHUNK_BYTES <= 67,108,864` (64 MiB) so raw chunk PUTs stay well below the 100 MB Free/Pro ceiling even with header overhead. |
| **Cloudflare CDN / Non-HTML Terms Risk** | Public hostnames proxied through `cloudflared` traverse Cloudflare's CDN edge and are subject to Cloudflare's Application Services / CDN terms restricting disproportionate non-HTML/video serving on Free/Pro/Business plans even with cache bypass enabled. Keep personal traffic modest; if heavy media/archive streaming grows, migrate transport to Cloudflare Zero Trust Private Networks (WARP) or direct WireGuard/VPN (recorded in `docs/threat-model.md`). |
| **Tunnel Routing** | Named `cloudflared` tunnel maps **only** `api.example.com` -> `http://127.0.0.1:8765` followed by a terminal `http_status:404` catch-all rule. No inbound router port forwarding, no non-loopback Uvicorn bind, no SMB exposure. |
| **Session & Challenge Cookies** | Same registrable domain (`drive.example.com` + `api.example.com` -> same-site). Full session cookie: `__Host-cc` (`Secure; HttpOnly; Path=/; SameSite=Lax`, **no `Domain` attribute**). Pre-auth challenge cookie: `__Host-cc_ch` (`Secure; HttpOnly; Path=/api/v1/auth; SameSite=Lax`, **no `Domain`**, 5-min TTL). Opaque 256-bit CSPRNG tokens; DB stores SHA-256 digests only. |
| **CORS & Origin Enforcement** | Exact `Access-Control-Allow-Origin: <CC_UI_ORIGIN>`, `Access-Control-Allow-Credentials: true`, `Vary: Origin`, explicit allowlisted methods (`GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS`) and headers (`Content-Type, X-CSRF-Token, If-Match, Idempotency-Key, X-Part-SHA256, Range`). All state-changing routes (including `/auth/login`) reject missing or mismatched `Origin` with `403`. |
| **Cache Policy** | Cloudflare edge Cache Rule bypasses caching across `api.example.com` and disables Automatic Platform Optimization, Auto Minify, Email Obfuscation, Rocket Loader, and body logging. Backend sets `Cache-Control: private, no-store` on **every** response (`200`, `201`, `202`, `204`, `206`, `4xx`, `5xx`). |
| **HSTS** | Enabled on `drive.example.com` and `api.example.com` only after verifying HTTPS and tunnel routing (`max-age=31536000; includeSubDomains` once verified). |

---

## 3. End-to-End Operational Flow Traces (Stage 1)

### 3.1 Login, MFA & Mandatory Password Change Trace
1. Browser submits `POST /api/v1/auth/login` (`Content-Type: application/json`, `Origin: https://drive.example.com`, `credentials: include`) with `{ email, password }`.
2. Backend checks exact `Origin`, parses strict JSON, checks account + trusted-IP rate limits (`auth_rate_limits`), normalizes email (`NFC` + `casefold`).
3. Backend fetches user (or runs dummy Argon2id verification against a fixed valid hash if unknown/inactive/deleted to equalize timing), bounded by an Argon2id semaphore (`max_concurrent_hashes = 2`).
4. On mismatch -> increments failure counters, applies progressive delay, logs `auth.login` (`result=denied`), returns generic `401` (`code: "invalid_credentials"`).
5. On password match (rehashes asynchronously/inline if Argon2id parameters upgraded):
   - If user has an `active` TOTP factor -> mints 5-min `challenges` row (`purpose='mfa_verify'`), sets `__Host-cc_ch`, returns `200` `{ status: "challenge_required", next_step: "totp_verify", csrf_token, expires_at }`.
   - Else if `must_change = 1` -> mints 5-min `challenges` row (`purpose='password_change'`), sets `__Host-cc_ch`, returns `200` `{ status: "challenge_required", next_step: "password_change", csrf_token, expires_at }`.
   - Else -> mints full `sessions` row (with `reauth_at = now`), sets `__Host-cc`, clears any `__Host-cc_ch`, returns `200` `{ status: "authenticated", user, csrf_token, session }`.
6. If TOTP required -> browser posts `POST /api/v1/auth/verify` with `__Host-cc_ch` + `X-CSRF-Token` + `{ code }`. Backend verifies TOTP (±1 step skew, atomically advancing `last_used_step`) or single-use recovery code (`UPDATE ... WHERE used_at IS NULL` + `rowcount == 1`). Consumes first challenge. If `must_change = 1`, mints `password_change` challenge (`mfa_completed = 1`); else mints full `__Host-cc` session.
7. If password change required -> browser posts `POST /api/v1/auth/change-password` with challenge cookie + `X-CSRF-Token` + `{ new_password }`. Rejects compromised/common passwords locally, hashes with Argon2id, sets `must_change = 0`, increments `auth_version`, revokes prior sessions, consumes challenge, mints fresh `__Host-cc` session.

### 3.2 Chunked Upload, Scan, Atomic Publish & Recovery Trace
1. `POST /api/v1/uploads` (`X-CSRF-Token`, `Idempotency-Key`): verifies active session, exact `Origin`, `W` or `RW` effective mask on active `parent_id`, filename safety (`names.py`), `declared_size <= CC_MAX_FILE_BYTES`, per-user quota (committed + in-flight reservations), concurrent upload cap, and free-space floor (`free - reserved_bytes >= CC_MIN_FREE_BYTES`).
2. If caller has `W`-only effective mask (`blind_submission = 1`), generates `-{8 hex}` CSPRNG suffix before normalizing name (retrying up to 5× internally so W-only callers never see `409`). If caller has `RW`/admin and `(parent_id, name_key)` collides with any `'pending'` or `'active'` sibling, returns `409 name_conflict`.
3. In one SQLite transaction: creates `objects` (`state='staging'`), invisible `nodes` (`state='pending'`), and `uploads` (`status='initiated'`, `chunk_size=CC_CHUNK_BYTES`). Pre-creates exclusive `staging/<object_id>.part` on the same NTFS volume without following reparse points. Returns `201`.
4. Browser sends sequential `PUT /api/v1/uploads/{id}/parts/{offset}` (default 8 MiB `application/octet-stream`, `X-Part-SHA256`). Backend acquires per-upload asyncio lock, verifies owner + current permission + exact `offset == durable_offset` (or idempotent duplicate matching recorded `(offset, byte_length, sha256)`), streams chunks in 64 KiB buffers off the event loop, enforces actual bytes even if `Content-Length` is absent, verifies part SHA-256, `flush` + `os.fsync`, records `upload_parts` and advances `uploads.durable_offset` in SQLite. Returns `200 { durable_offset }`.
5. `POST /api/v1/uploads/{id}/complete`: verifies `durable_offset == declared_size`, writes `jobs` (`kind='upload_finalize'`) + transitions `uploads.status = 'completing'`, returns `202` with status resource URL.
6. Background worker streams full staging `.part` file to verify exact byte length and full SHA-256 (matching optional `client_sha256`), sniffs magic bytes (`detected_mime`), runs local malware scanner with cloud sample submission disabled and `CC_SCAN_TIMEOUT_SECONDS`. Any scanner error, timeout, or detection moves file to `staging/quarantine/<object_id>`, marks `uploads.status = 'quarantined'`, `objects.state = 'quarantined'`, deletes pending `nodes` row, and audits.
7. Clean file -> writes `operations` journal row (`kind='publish_upload', phase='prepared'`), rechecks active session/user/grant/parent, atomically renames `staging/<id>.part` -> `objects/ab/cd/<id>` using **no-clobber** same-volume move (`os.link` + `os.unlink` or Win32 `MoveFileExW` without `MOVEFILE_REPLACE_EXISTING`). In final SQLite transaction: rechecks user active, grant still permits `W`, parent still `active`, pending node revision unchanged; flips `objects.state='ready'`, `nodes.state='active'`, `uploads.status='completed'`, `operations.phase='completed'`, and writes `upload.completed` audit event.
8. **Crash recovery on startup** (before accepting traffic): scans open `operations` and non-terminal `uploads`. Truncates partial `.part` tails to `durable_offset`, quarantines shorter-than-durable files, finishes valid `prepared`/`executing` publishes if destination object exists and SHA-256 matches (or holds as `needs_review` if grant/user was revoked), flags missing committed objects as `objects.state = 'missing'`, and **never** deletes unexplained files.

### 3.3 Download & Preview Trace
1. `GET`/`HEAD /api/v1/files/{id}/content` (or `/preview`): authenticates session, verifies `R` effective mask on containing folder (returns `404` if unauthorized, hidden, trashed, or pending; never `403` for non-readable resources), verifies objects volume healthy (`503 storage_unavailable` if objects volume offline), verifies `objects.state == 'ready'` (`503 object_unavailable` if flagged `'missing'`).
2. Parses single `Range` header (`bytes=start-end`, `bytes=start-`, `bytes=-suffix`); rejects multi-range or invalid range with `416` + `Content-Range: bytes */<size>`.
3. Sets `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`, `ETag: "\"<sha256>\""`, `Accept-Ranges: bytes`, and safe RFC 5987 `Content-Disposition`.
4. For `/preview`: allows inline rendering **only** for validated safe image types (bounded size/dimensions), locally bundled PDF viewer with `Content-Security-Policy: default-src 'none'; sandbox`, and credentialed audio/video range streams. Forces `Content-Disposition: attachment` for HTML, SVG, JS, XML, executables, archives, unknown types, or extension/magic-byte mismatches.
5. Streams file in bounded chunks (64–256 KiB) without buffering into memory; rechecks active user, `auth_version`, and folder `R` grant periodically (every 16 MiB or 15 seconds) and aborts stream on revocation. Records server bytes sent in `events` (`file.download` / `file.preview`).

### 3.4 Outage & Heartbeat Trace
- **State DB volume unavailable**: Fail closed with generic `503 Service Unavailable` (`code: "service_unavailable"`, no stack traces or paths).
- **Objects volume unavailable (State DB healthy)**: Auth, `/heartbeat`, `/dashboard` status, `/admin/device`, `/admin/jobs`, `/activity` remain available; `/heartbeat` returns `503` with `code: "storage_unavailable"` (or `200` on `/admin/device` showing `objects_volume: "unavailable"`). All file reads, previews, uploads, and purges fail closed with `503 storage_unavailable`. System **never** infers file deletion from an unavailable volume.
- **Browser heartbeat (`GET /api/v1/heartbeat`)**: Polls every 15s while tab visible; does **not** touch `sessions.last_interaction_at`. Exponential backoff with jitter up to 60s. State machine:
  - Fresh `200` -> `Connected`
  - 1–2 transient network/502/504 misses -> `Reconnecting` (marks cached metrics stale)
  - 3 consecutive misses -> `Disconnected`
  - `503` (`storage_unavailable`) -> `Storage unavailable`
  - Other `5xx` -> `Server error`
  - `401` -> clears TanStack Query cache & redirects to Sign-In

### 3.5 Backup & Restore Trace
1. Nightly scheduled task (separate Windows backup identity) and pre-migration hook acquires backup lock (`store_metadata.purge_blocked_by_backup_run_id`), blocking permanent purges while allowing new uploads to continue.
2. Takes SQLite online backup (`sqlite3.Connection.backup()`) to staging snapshot directory on the **independent physical backup disk** (`CC_BACKUP_VOLUME_GUID != CC_VOLUME_GUID`).
3. Derives manifest of all committed objects (`objects.state = 'ready'`, including trashed files) from the SQLite snapshot, pins those object IDs until verified, and copies immutable object files plus config template, Alembic revision, key version metadata, and restore runbook. Excludes `staging/` in-flight `.part` files.
4. Verifies backup SQLite `PRAGMA integrity_check` (`ok`), `PRAGMA foreign_key_check` (0 rows), and manifest object counts, sizes, and SHA-256 digests. Marks `backup_runs.status = 'verified'` only after all checks pass, then releases purge block. Enforces 7 daily + 4 weekly retention generations.
5. **Quarterly Restore Drill**: Stop `cloudflared` and API service -> preserve damaged store -> restore snapshot to clean isolated paths -> recover offline key ring -> verify DB integrity + object manifest -> reset any `pending`/`in-flight` uploads and jobs -> revoke all `sessions` and `challenges` -> review account/grant diffs since snapshot -> test login, denial, sample download, and trash restore -> record RTO elapsed time before reopening traffic.

---

## 4. Stage 2 Validation: Configuration Contract & Module Mapping

### 4.1 Configuration Contract

Every setting is validated by `backend/app/config.py` (Pydantic Settings) or Vite build-time env (`VITE_API_BASE_URL`). Production (`CC_ENV=production`) **fails fast at startup** if any placeholder domain (`example.com`), non-loopback bind, missing volume GUID, or insecure default is present.

| Variable | Scope | Type / Unit | Default | Validation & Production Rules | Restart Required |
|---|---|---|---|---|---|
| `VITE_API_BASE_URL` | Frontend (public) | HTTPS URL | None (required) | Production must be `https://api.<domain>/api/v1`; dev relative `/api/v1` or local HTTPS. No secrets. | Rebuild |
| `CC_ENV` | Backend | Enum | `development` | `development` \| `test` \| `production`. | Yes |
| `CC_UI_ORIGIN` | Backend | Exact origin | None (required) | Exact `scheme://host[:port]`, no trailing slash, no wildcard, no `*.vercel.app` or `example.com` in prod. | Yes |
| `CC_API_HOST` | Backend | Hostname | None (required) | Expected `Host` header value; rejects unknown `Host` headers and `example.com` in prod. | Yes |
| `CC_BIND_HOST` | Backend | IP address | `127.0.0.1` | Production **must** be loopback (`127.0.0.1` or `::1`). Non-loopback rejected at boot. | Yes |
| `CC_PORT` | Backend | Int (TCP port) | `8765` | `1024..65535`. | Yes |
| `CC_VOLUME_GUID` | Backend | Windows GUID | None (required in prod) | `\\?\Volume{...}\`; verified against `CC_STORAGE_ROOT` at startup & periodically. | Yes |
| `CC_STORAGE_ROOT` | Backend | Absolute path | None (required) | Local NTFS directory, not a sync folder, not a reparse point, must match `CC_VOLUME_GUID` and sentinel. | Yes |
| `CC_DB_PATH` | Backend | Absolute path | `<STORAGE_ROOT>\state\crowncloud.db` | Local NTFS only (no SMB/UNC/network share). | Yes |
| `CC_KEY_FILE` | Backend | Absolute path | None (required) | Restricted ACL file outside repo/storage root holding versioned AEAD + CSRF keys; rejected if world/group readable. | Yes |
| `CC_LOG_DIR` | Backend | Absolute path | None (required) | Restricted rotating JSON log directory outside repo & frontend build. | Yes |
| `CC_CHUNK_BYTES` | Backend | Int (bytes) | `8388608` (8 MiB) | `1048576` (1 MiB) .. `67108864` (64 MiB) to stay safely under Cloudflare 100 MB limit. | Yes (new uploads) |
| `CC_MAX_FILE_BYTES` | Backend | Int (bytes) | `10737418240` (10 GiB) | Must be `>= CC_CHUNK_BYTES` and explicitly bounded below volume capacity. | Yes |
| `CC_MIN_FREE_BYTES` | Backend | Int (bytes) | `10737418240` (10 GiB) | Hard free-space reserve floor; uploads rejected with `507` when `free - reserved < CC_MIN_FREE_BYTES`. | Yes |
| `CC_MAX_CONCURRENT_UPLOADS_PER_USER` | Backend | Int | `4` | `1..16`; caps simultaneous pending reservations per user. | Yes |
| `CC_UPLOAD_TTL_SECONDS` | Backend | Int (seconds) | `86400` (24h) | `300..604800`; expiry window for incomplete uploads. | Yes |
| `CC_SESSION_IDLE_SECONDS` | Backend | Int (seconds) | `1800` (30m) | `300..86400`; idle timeout excluding heartbeat polling. | Yes |
| `CC_SESSION_MAX_SECONDS` | Backend | Int (seconds) | `43200` (12h) | `>= CC_SESSION_IDLE_SECONDS`, max `604800`. | Yes |
| `CC_REAUTH_WINDOW_SECONDS` | Backend | Int (seconds) | `300` (5m) | `60..900`; freshness window for sensitive actions (MFA, admin promotion, purge). | Yes |
| `CC_TRUSTED_PROXY_IPS` | Backend | CSV IPs | `127.0.0.1,::1` | Only requests from loopback `cloudflared` may supply `CF-Connecting-IP` for rate-limiting/audit. | Yes |
| `CC_SCANNER_PATH` | Backend | Absolute path | None (required in prod) | Verified local scanner binary with offline/no-cloud flags; fail closed if missing/errored. | Yes |
| `CC_SCAN_TIMEOUT_SECONDS` | Backend | Int (seconds) | `120` | `10..1800`; bounded scan execution; timeout quarantines upload. | Yes |
| `CC_TUNNEL_METRICS_URL` | Backend | Loopback URL | `None` (optional) | Must target `127.0.0.1` or `::1` only (e.g., `http://127.0.0.1:20241/ready`). | Yes |
| `CC_BACKUP_ROOT` | Backend / Ops | Absolute path | None (required for backups) | Absolute path on physically separate disk (`CC_BACKUP_VOLUME_GUID != CC_VOLUME_GUID`). | Yes |
| `CC_BACKUP_VOLUME_GUID` | Backend / Ops | Windows GUID | None (required for backups) | Verified distinct physical disk number/GUID from primary storage volume. | Yes |

### 4.2 Requirement-to-Module-to-Test Mapping

| Requirement Domain | Backend Module(s) | Frontend Module(s) | Ops / Docs | Owning Test Suites |
|---|---|---|---|---|
| Config, volume sentinel, SQLite WAL + >=3.51.3 check | `app/config.py`, `app/db/engine.py`, `app/storage/volume.py`, `app/cli.py`, `migrations/` | `src/api/client.ts` | `ops/windows/preflight.ps1` | Stage 4 CLI/migration checks, Stage 5 DB tests, Stage 9 missing-volume tests |
| Auth, Argon2id, sessions, CSRF, Origin, rate limits, MFA | `app/security/passwords.py`, `sessions.py`, `csrf.py`, `mfa.py`, `rate_limits.py`, `api/routes/auth.py` | `src/features/auth/` | `docs/threat-model.md` | Stage 5 auth/TOTP/CSRF/reauth tests, Stage 7 HTTPS/CORS tests, Stage 8 E2E |
| RBAC + folder ACLs, blind W-only, hidden descendants | `app/security/policy.py`, `api/dependencies.py`, `api/routes/users.py`, `grants.py`, `nodes.py` | `src/features/files/`, `shared/`, `users/` | `docs/authorization-matrix.md` | Stage 5 ACL/concurrency tests, Stage 8 multi-account Playwright E2E |
| Names, chunked uploads, scanner, atomic publish, recovery | `app/storage/names.py`, `transfers.py`, `scanner.py`, `reconciliation.py`, `integrity.py`, `api/routes/uploads.py`, `services/jobs.py` | `src/features/transfers/`, `files/` | `docs/schema.md`, `openapi.yaml` | Stage 5 upload/collision tests, Stage 9 boundary/multi-GiB/crash recovery |
| Downloads, ranges, safe previews, trash & admin purge | `app/api/routes/downloads.py`, `trash.py`, `storage/transfers.py` | `src/features/files/`, `recent/`, `trash/` | `docs/openapi.yaml` | Stage 5 range/trash/restore tests, Stage 8 previews/downloads E2E |
| Monitoring, heartbeat, metrics, audit logs, backups | `app/services/metrics.py`, `audit.py`, `backups.py`, `api/routes/monitoring.py`, `activity.py` | `src/features/dashboard/`, `monitoring/`, `settings/` | `ops/windows/backup.ps1`, `restore-drill.ps1` | Stage 5 audit/backup tests, Stage 7 real disk metrics, Stage 9 restore |
| Windows services, Vercel deploy, tunnel & remote acceptance | `app/main.py` | `frontend/vercel.json`, `vite.config.ts` | `ops/windows/*.ps1`, `ops/checks/verify-remote.ps1` | Stage 10–14 preflight, reboot, deploy & mobile-network acceptance |

---

## 5. Recorded Deviations & Resolved Design Decisions

### Deviations Requiring Action Before Later Stages
- **DEV-01 (Resolved in Stage 4):** Host system Python `3.13.6` bundled SQLite `3.50.4` (< required `3.51.3`). Resolved in Stage 4 by pinning **CPython `3.13.18`** (`backend/.python-version` + `uv.lock`), which ships **SQLite `3.53.1`**, and enforcing a hard startup guard (`sqlite3.sqlite_version_info >= (3, 51, 3)`) in `backend/app/db/engine.py`.
- **DEV-02 (Operational — Stage 10):** Host firmware supports only Modern Standby (`S0 Low Power Idle`), not S3/Hibernate. Action: disable AC standby in Stage 10 preflight and verify unattended cold boot + network readiness.
- **DEV-03 (Operational — Stage 10):** CIM disk/volume queries failed inside the sandboxed shell; `C:\` and `P:\` physical disk separation and backup device independence remain unverified until on-host Stage 10 preflight.
- **DEV-04 (Decision Needed Before Stage 4/10):** Select the exact local malware scanner binary (`MpCmdRun.exe` with cloud MAPS disabled vs local `clamd`/`clamscan`). Stage 3 specifies the fail-closed scanner contract and quarantine flow independent of vendor binary.

### Stage 3 Resolved Design Decisions (Additive to Baseline)
1. **Opaque UUIDv4 identifiers** for `users`, `sessions`, `challenges`, `nodes`, `objects`, `uploads`, `operations`, `jobs`, `backup_runs` (122 bits CSPRNG entropy; prevents ID enumeration and creation-time leakage).
2. **Immutable synthetic root node**: `parent_id IS NULL`, `creator_id IS NULL`, `kind = 'folder'`, `state = 'active'`, `depth = 0`, `name = ''`, `name_key = ''`. Grants cannot target the synthetic root; admins create top-level personal/shared folders beneath it.
3. **Blind (`W`-only) submission suffix**: Server appends `-{8 lowercase hex}` (before file extension for files; at end for folders) with up to 5 internal retries before checking `(parent_id, name_key)` uniqueness, eliminating all `409` collision probes.
4. **Schema helper tables & columns**: Added `users.quota_bytes` (nullable, enforcing Section 5 per-user quota), `store_metadata` (singleton DB-to-disk sentinel binding + backup purge lock), and `auth_rate_limits` (restart-safe progressive delays & lockouts).
5. **Retired user identity**: `users` rows are never hard-deleted (DB trigger enforced). On deletion, `email_key` is rewritten to `'deleted:' || id || ':' || email_key` so `UNIQUE(email_key)` holds while allowing future re-registration under a fresh `users.id` without disturbing historical audit references or files.
6. **Recovery code storage**: 10 single-use codes formatted `XXXX-XXXX-XXXX-XXXX` (4-char prefix + 80-bit random secret), Argon2id-hashed with prefix lookup for O(1) verification and offline brute-force resistance.
7. **Fresh authentication window**: `sessions.reauth_at` enforces a 5-minute (`CC_REAUTH_WINDOW_SECONDS = 300`) recency check for TOTP enrollment/replacement/disablement, recovery-code rotation, admin promotion, user deletion, and permanent trash purge.
8. **Session listing sub-route**: Added `GET /api/v1/users/{id}/sessions` (admin-only) alongside Section 6's `DELETE /api/v1/users/{id}/sessions` so the Admin Users tab can inspect active sessions without exposing token digests.
