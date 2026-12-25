# CrownCloud | Threat Model & Security Architecture (Stage 3)

Scope: CrownCloud v1 (React SPA on Vercel -> Cloudflare Named Tunnel -> Local Windows FastAPI/Uvicorn -> Local NTFS SQLite + Object Store -> Independent Physical Backup).  
Methodology: Asset-driven **STRIDE** analysis, trust-boundary review, negative-case controls, and explicit residual risk disclosure.

---

## 1. Protected Assets

| ID | Asset | Security Properties | Impact if Compromised |
|---|---|---|---|
| **A1** | User file bytes (`objects/`) | Confidentiality, Integrity, Availability | Private document theft, silent corruption, ransomware loss. |
| **A2** | Metadata & ACL database (`state/crowncloud.db`) | Integrity, Confidentiality, Availability | Privilege escalation, unauthorized disclosure of names/counts, lost commits. |
| **A3** | Credentials & cryptographic material (`password_hash`, `totp_factors.encrypted_seed`, `CC_KEY_FILE`, tunnel creds) | Confidentiality, Integrity | Account takeover, MFA bypass, forged CSRF tokens. |
| **A4** | Session & challenge cookies (`__Host-cc`, `__Host-cc_ch`) | Confidentiality, Binding, Revocability | Session hijacking, privilege persistence after revocation. |
| **A5** | Staging / quarantine files (`staging/`) | Isolation, Non-execution | Malware execution on host, path traversal, arbitrary file overwrite. |
| **A6** | Offline/local encrypted backups (`CC_BACKUP_ROOT`) | Integrity, Confidentiality, Independence | Total data loss on drive failure, fire, theft, or host ransomware. |
| **A7** | Audit logs (`events` + rotating log files) | Integrity (append-only), Sanitization | Repudiation, credential leakage into logs. |

---

## 2. Trust Boundaries & Adversary Model

### Trust Boundaries
1. **TB1 (Browser <-> Vercel Static Origin)**: Browser trusts Vercel to serve untampered JS/HTML/CSS. A compromised Vercel deployment or DNS account can execute arbitrary JS in the user's origin and call the API with the user's session cookie.
2. **TB2 (Browser <-> Cloudflare Edge <-> `cloudflared`)**: Cloudflare terminates visitor TLS and can observe plaintext HTTP payloads, credentials, cookies, and file bytes. Explicitly a **trusted proxy**, not E2EE.
3. **TB3 (`cloudflared` <-> Local Uvicorn `127.0.0.1:8765`)**: Loopback-only HTTP on the Windows host. Separate Windows service accounts isolate `cloudflared` (zero NTFS storage rights) from the CrownCloud API process.
4. **TB4 (API Process <-> NTFS Storage, SQLite, Local Scanner)**: API service account runs without Administrator privileges or interactive login, with ACL access strictly limited to runtime, config/logs, and configured storage root.
5. **TB5 (Primary Host <-> Backup Identity & Physical Backup Disk)**: Separate backup identity and physically separate disk prevent the API service account from modifying or deleting prior backup generations.

### Adversary Profiles
- **T1 — Unauthenticated Internet Attacker**: Probes `api.example.com`, attempts credential stuffing, open docs/metrics discovery, CORS/CSRF forgery, and DoS.
- **T2 — Malicious Authenticated Regular User (`R`, `W`, or `RW`)**: Attempts IDOR/UUID guessing, existence probing inside `W`-only folders, traversing denied `mask=0` subtrees, renaming/trashing protected shared subtrees, uploading malware/XSS/SVG payloads, or exhausting disk space.
- **T3 — Malicious / Compromised Cross-Origin Website**: Drives victim's browser to send authenticated cross-site requests or read responses.
- **T4 — Compromised Host Process / Local Unprivileged Account / Ransomware**: Attempts to read `CC_KEY_FILE`, tamper with backups, follow NTFS reparse points/symlinks, or corrupt SQLite WAL state.
- **T5 — Physical Theft / Hardware Failure / Power Loss**: Power cut mid-upload/mid-publish, primary SSD failure, or missing data volume on cold boot.

---

## 3. STRIDE Threat Catalog & Mitigations

### S — Spoofing & Authentication Threats

| ID | Threat | Attack Vector / Negative Case | Architectural Control | Verification |
|---|---|---|---|---|
| **TH-S1** | Password brute-force & credential stuffing | High-rate `POST /auth/login`, account enumeration via timing or distinct errors, weak/breached passwords. | Argon2id (`64 MiB, t=3, p=1`, semaphore-bounded concurrency), dummy Argon2id verification on unknown/inactive accounts, identical `401 invalid_credentials` response, persistent account + trusted-IP rate limits (`auth_rate_limits`) with progressive delays, local breached/common password deny-list, no default passwords or public registration. | Stage 5 auth timing/rate-limit tests |
| **TH-S2** | MFA / TOTP replay & recovery-code reuse | Replaying a valid 6-digit TOTP within the 30s/±1 skew window, or racing two concurrent requests with the same recovery code. | TOTP seeds encrypted with AES-256-GCM (versioned external key, unique 96-bit nonce). `totp_factors.last_used_step` atomically checked & updated inside `BEGIN IMMEDIATE` rejecting `step <= last_used_step`. Recovery codes consumed atomically via `UPDATE ... WHERE used_at IS NULL` checking `rowcount == 1`. | Stage 5 TOTP replay & concurrent recovery tests |
| **TH-S3** | Multi-step login bypass | Skipping `totp_verify` or `password_change` challenge by calling data routes with `__Host-cc_ch`, or bypassing MFA when admin reset a password. | Separate `challenges` table & `__Host-cc_ch` cookie (`Path=/api/v1/auth`). Data routes accept ONLY `__Host-cc` from `sessions`. When both TOTP and `must_change=1` apply, `mfa_verify` MUST complete (`mfa_completed=1`) before `password_change` challenge is issued. | Stage 5 challenge state-machine tests |
| **TH-S4** | Spoofed client IP headers | External client injects forged `CF-Connecting-IP` or `X-Forwarded-For` to bypass IP rate limits. | Proxy client IP headers accepted **only** when TCP peer address is in `CC_TRUSTED_PROXY_IPS` (`127.0.0.1, ::1`) AND host header matches `CC_API_HOST`. | Stage 5 proxy-header trust tests |
| **TH-S5** | Session fixation, hijacking & stale privilege persistence | Stolen token after logout/password-reset/grant-change; browser token stolen via XSS from `localStorage`; subdomain cookie injection. | Opaque 256-bit CSPRNG token stored as SHA-256 digest only. `__Host-cc` (`Secure; HttpOnly; Path=/; SameSite=Lax`, no `Domain`). Zero tokens in `localStorage`. Rotated on login, reauth, and privilege change. `users.auth_version` checked on every request and incremented on password change, MFA disable, grant change, or disablement. 30m idle (heartbeat excluded) / 12h absolute expiry. | Stage 5 session lifecycle tests, Stage 7/13 cookie flag checks |

### T — Tampering & Cross-Origin Threats

| ID | Threat | Attack Vector / Negative Case | Architectural Control | Verification |
|---|---|---|---|---|
| **TH-T1** | Cross-Site Request Forgery (CSRF) & Login CSRF | Malicious origin submits form/fetch to `/auth/login`, `/folders`, `/uploads`, `/users`, or `/trash`. | Exact `Origin` header check against `CC_UI_ORIGIN` on **every** mutation including `/auth/login` (`403 origin_forbidden`). Login accepts `application/json` only (rejecting `application/x-www-form-urlencoded` / `text/plain`). All authenticated & challenge mutations require `X-CSRF-Token` bound via HMAC to `session.id + csrf_nonce` (stored in JS memory only). Exact CORS allowlist (`Vary: Origin`, no wildcards, no preview domains). | Stage 5 CSRF/Origin tests, Stage 7 CORS tests, Stage 14 remote origin test |
| **TH-T2** | Path traversal, Windows ADS & reserved device names | Submitting `..\..\Windows\...`, `file.txt:stream`, `CON.txt`, trailing dots/spaces, NUL/bidi chars, or reparse points/symlinks in `staging/` or `objects/`. | Object paths derived strictly as `objects/{uuid[0:2]}/{uuid[2:4]}/{uuid}` — zero user path components ever touch the filesystem. Strict NFC + Windows filename validator (`names.py`). Reparse-point check on storage root, staging, and object directories. | Stage 5 `names.py` fuzz/unit tests, Stage 10 preflight |
| **TH-T3** | Upload tampering, overwrite & crash inconsistency | Resuming upload with tampered bytes, uploading over an existing object, or power cut between filesystem rename and SQLite commit. | Sequential offsets with per-upload lock, per-part `X-Part-SHA256` verification, `flush` + `fsync` before DB offset commit, full-file streaming SHA-256 verification, no-clobber same-volume atomic rename, `operations` write-ahead journal, and idempotent startup reconciliation before serving traffic. | Stage 9 interrupted upload & publish-crash recovery tests |
| **TH-T4** | Concurrent edit race & last-admin lockout | Two admins simultaneously demote/disable each other leaving 0 active admins; two users concurrently rename the same file. | Optimistic concurrency `If-Match` revision on `PATCH /nodes/{id}` (`412 Precondition Failed`). SQLite `BEGIN IMMEDIATE` + engine-level `trg_users_protect_last_active_admin` trigger makes 0 active admins structurally impossible. | Stage 5 concurrent last-admin & `If-Match` tests |
| **TH-T5** | Stored XSS / Active Content Execution via Previews | Attacker uploads malicious `.html`, `.svg`, `.xhtml`, JS-embedded PDF, or polyglot disguised with `.png` extension. | Magic-byte MIME sniffing on server (`detected_mime`). `/files/{id}/content` and `/preview` always send `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`. HTML, SVG, scripts, unknown, and mismatched types force `Content-Disposition: attachment`. PDFs render only via locally bundled patched PDF viewer with active content disabled and `CSP: default-src 'none'; sandbox`. Zero third-party viewer URLs. | Stage 5 preview header tests, Stage 8 Playwright preview checks |

### R — Repudiation & Audit Threats

| ID | Threat | Attack Vector / Negative Case | Architectural Control | Verification |
|---|---|---|---|---|
| **TH-R1** | Tampering with or deleting audit history | Compromised app query or retired user deletion wiping audit logs. | `events` table protected by `trg_events_no_update` and `trg_events_no_delete` triggers. Audit events committed inside the same SQLite transaction as state mutations. Retired users keep immutable `users.id` (`ON DELETE RESTRICT`). | Stage 5 audit append-only & deleted-user tests |
| **TH-R2** | Secret leakage into logs or error responses | Passwords, cookies, CSRF tokens, TOTP seeds, recovery codes, raw request bodies, or Windows file paths written to logs or `problem+json`. | Centralized redaction filter in `audit.py` and rotating JSON logger; `problem+json` returns only safe `code`, `detail`, `request_id`, and field names. Detailed logs are admin-only. | Stage 5 log-redaction tests, Stage 14 remote log inspection |

### I — Information Disclosure Threats

| ID | Threat | Attack Vector / Negative Case | Architectural Control | Verification |
|---|---|---|---|---|
| **TH-I1** | Existence oracles & blind-uploader leakage | `W`-only user probes existing file names via `409` collisions or guesses child UUIDs; `R`/`RW` user discovers hidden `mask=0` folders via breadcrumbs, pagination counts, search, or `403` vs `404` differences. | Blind `W`-only submissions always get CSPRNG random suffix before uniqueness check (never `409`). Authorization applied before pagination, counts, and search. Indistinguishable `404` for all non-readable resources (`mask=0`, ungranted, pending, trashed, nonexistent, and non-root `W`-only probes). Unauthorized ancestors stripped from breadcrumbs. | Stage 5 & Stage 8 multi-account oracle tests |
| **TH-I2** | Edge/browser caching of private files & metadata | Cloudflare CDN or shared browser caches `200`/`206` file bytes, previews, or `/auth/me`. | Cloudflare Cache Rule bypasses entire `api.example.com` host; backend sends `Cache-Control: private, no-store` on **every** response including `206` partial content and errors; frontend disables Service Worker caching and clears TanStack Query cache on logout/401/identity switch. | Stage 7 logout cleanup, Stage 13/14 cache header verification |
| **TH-I3** | Public metadata / schema exposure | Unauthenticated scraping of `/docs`, `/openapi.json`, `/metrics`, or detailed `/health`. | FastAPI default `/docs`, `/redoc`, `/openapi.json` disabled; admin-gated OpenAPI served only after authentication. Zero public health/version/disk details. | Stage 5 & Stage 14 anonymous denial tests |
| **TH-I4** | Exposure of physical host details to regular users | Regular user inspects physical disk size, hostname, OS, SMART, or other users' activity. | `/admin/device`, `/admin/backups`, `/admin/jobs`, and physical disk metrics in `/storage` strictly enforce `role == 'admin'`. | Stage 5 & Stage 8 role scoping tests |

### D — Denial of Service & Availability Threats

| ID | Threat | Attack Vector / Negative Case | Architectural Control | Verification |
|---|---|---|---|---|
| **TH-D1** | Disk exhaustion & upload reservation bombing | Uploading massive files, sending chunk without `Content-Length`, or opening hundreds of abandoned upload reservations. | Enforce `CC_MAX_FILE_BYTES`, per-user `quota_bytes`, `CC_MAX_CONCURRENT_UPLOADS_PER_USER`, and `CC_MIN_FREE_BYTES` reserve floor (`507`). Enforce actual streamed byte count regardless of `Content-Length`. Expire abandoned uploads via `upload_expire` job. Never fill system drive. | Stage 5 quota/507 tests, Stage 9 boundary/low-space tests |
| **TH-D2** | CPU / memory exhaustion | Concurrent Argon2id floods, buffering multi-GiB uploads/downloads in RAM, deep folder cycles, or multi-range HTTP amplification. | Argon2id concurrency semaphore; streaming 64 KiB–256 KiB buffers off event loop; hard folder `depth <= 64` DB check + cycle validation; single byte-range only (`416` on multi-range); bounded scan timeout (`CC_SCAN_TIMEOUT_SECONDS`). | Stage 9 multi-GiB peak memory benchmark |
| **TH-D3** | Silent corruption or empty-store initialization on missing disk | Data volume disconnects/BitLocker locked on boot; app creates fresh empty SQLite DB or infers files were deleted. | Explicit offline initialization required (`cc init-store`). Startup verifies `CC_VOLUME_GUID`, NTFS filesystem, sentinel match, and existing DB. State DB unavailable -> fail closed generic `503`. Objects volume unavailable -> `503 storage_unavailable`, never deletes metadata. SQLite `>= 3.51.3` WAL-reset fix enforced at boot. | Stage 9 missing-storage simulation, Stage 11 reboot tests |

### E — Elevation of Privilege & Malware Threats

| ID | Threat | Attack Vector / Negative Case | Architectural Control | Verification |
|---|---|---|---|---|
| **TH-E1** | Malware upload & host execution | User uploads ransomware/trojan/macro; Windows or scanner executes it or leaks private file to vendor cloud. | Staged under opaque ID in non-executable ACL-restricted `staging/`. Local scanner invoked with **cloud sample submission disabled** and bounded timeout; fail closed into `staging/quarantine/` on detection, error, or timeout. Staging files are never executed, unpacked, or served. | Stage 5 scanner fail-closed tests, Stage 10 scanner privacy check |
| **TH-E2** | Service account privilege abuse & backup destruction | Compromised API service or `cloudflared` attempts system admin takeover or deletes backup snapshots. | `cloudflared` runs under separate low-priv service account with zero storage ACLs. API runs under WinSW restricted service account (no admin, no interactive login, no writable executable dir). Backups run under independent backup account to a physically separate drive; API account has **no** write/delete rights to `CC_BACKUP_ROOT`. | Stage 10 ACL preflight, Stage 11 service isolation verification |
| **TH-E3** | Unapproved admin promotion or destructive action on stale session | Attacker with brief unlocked-tab access promotes account to admin, disables MFA, or permanently purges trash. | Mandatory fresh authentication (`reauth_at <= 300s`) via `POST /auth/reauth` for admin promotion, user deletion, password reset, grant updates, TOTP changes, recovery-code rotation, and permanent purge. | Stage 5 fresh-auth enforcement tests |

---

## 4. Explicitly Accepted Residual Risks & Operational Mitigations

1. **Cloudflare Plaintext Visibility (Trusted Proxy Model)**: Cloudflare terminates TLS and can inspect traffic in transit. *Mitigation*: Acceptable per v1 design; if zero-intermediary confidentiality is later required, adopt client-side E2EE or direct WireGuard/VPN (requires redesigning server-side preview, scanning, and key recovery).
2. **Vercel Frontend Supply-Chain Risk**: A compromised Vercel account or malicious build could serve altered JS capable of using active browser sessions. *Mitigation*: Enforce MFA on Vercel, Git host, and DNS; pin `package-lock.json`; inspect build bundles for secrets; exclude preview domains from production CORS.
3. **Already-Delivered Download Bytes**: Mid-stream grant revocation aborts subsequent chunks immediately, but bytes already delivered to a client cannot be recalled. *Mitigation*: Periodic stream authorization checks + audit logging of bytes sent.
4. **Local Malware Scanner Limits**: Local offline scanning reduces risk without guaranteeing detection of zero-day or encrypted payloads. *Mitigation*: Never execute/unpack files on host; enforce `nosniff`, strict CSP sandbox, and attachment downloads for active content.
5. **Cloudflare Free/Pro Non-HTML CDN Terms**: Heavy sustained video/archive proxying over a public `cloudflared` hostname may violate Cloudflare CDN terms. *Mitigation*: Monitor app transfer volume; migrate to Cloudflare Zero Trust Private Networks (WARP) or direct VPN if traffic grows.
6. **Physical Theft / Fire / Ransomed Host**: Local backups on a connected disk are still exposed to site disaster. *Mitigation*: Rotate an encrypted offline backup drive off-site and store recovery keys separately offline.
