# CrownCloud | Implementation architecture

Design proposal • Stages 1–2 • Windows home server, single PC, single storage volume in v1

## 1. Deployment and trust boundaries

The browser downloads the React application from https://drive.example.com on Vercel. JavaScript talks directly to https://api.example.com/api/v1 on the same registrable domain. Replace both examples with domains you control. Vercel serves static assets and SPA fallbacks only. No Vercel API routes, transfer rewrites, external document viewers, analytics, remote fonts or service-worker caches for private data. Protect Vercel deployments and DNS accounts with MFA. A compromised frontend could act with the user's session.

Cloudflare proxies HTTPS to a named outbound cloudflared tunnel. Route only the API hostname to http://127.0.0.1:8765 with a final 404 rule. Plain HTTP is restricted to the same machine's loopback. No inbound router ports, public Uvicorn listener, SMB exposure or file server. Require HTTPS remotely, enable HSTS after verification, bypass caching across the API host and set Cache-Control: private, no-store on every response including partial downloads and errors. Disable transformations and body logging. Check provider terms and quotas for expected file/media traffic before rollout.

Cloudflare terminates visitor TLS and can process plaintext in transit, including credentials and uploads. This is local persistent storage with a trusted proxy, not end-to-end encryption. A requirement that no intermediary can read bytes would require a different transport or client encryption and a new preview, scanning and key-recovery design. Downloads intentionally create copies on recipient devices.

For short tests, serve a disposable built UI and API from one local origin through a Quick Tunnel using relative /api/v1, a temporary exact origin allowlist and disposable data. Shut it down afterward. Random URLs and unrelated vercel.app / trycloudflare.com sites are unsuitable for reliable production cookies. Use a named tunnel for boot persistence.

## 2. Windows and physical layout

| Location (illustrative) | Purpose and rights |
|---|---|
| C:\Program Files\CrownCloud | Pinned runtime, application, service wrapper. Administrators install, API reads and executes only |
| C:\ProgramData\CrownCloud | Separate restricted config, keys and rotating logs. No writable executable directories |
| D:\CrownCloud\state | Local NTFS SQLite database with WAL and shared memory files |
| D:\CrownCloud\staging | Exclusive per-upload temporary files and quarantine |
| D:\CrownCloud\objects\ab\cd\<generated-id> | Immutable file bytes, sharded by opaque ID, no user path components |
| E:\CrownBackup | Separate physical device, versioned encrypted snapshots under independent backup identity |

Example letters only. Verify volume GUID, expected sentinel, filesystem, ACLs, available space and writability before serving data. Never silently initialize an empty store when a disk disappears. Require explicit offline initialization. Keep state and objects out of sync folders. If state is unavailable, fail closed with generic 503. If only objects are down, keep authenticated status available and reject dependent operations. Never infer deletion from an unavailable disk.

Run one Uvicorn worker under a pinned, verified Windows service wrapper such as WinSW with a restricted service identity, no interactive login, no administrator membership and access only to required application resources and data. Use a separate identity for cloudflared with no storage rights. Protect credentials from process arguments and logs. Use automatic startup, bounded restart backoff, graceful shutdown, absolute paths and Event Log reporting. A dedicated scheduled backup task runs without interactive login. Test ACLs under actual identities.

Keep Windows login protection enabled. Verify boot without a preboot prompt under the chosen BitLocker policy, data volume availability before login, firmware behavior without peripherals, AC sleep policy, time sync and Ethernet or an all-users auto-connect Wi-Fi profile. Prefer Ethernet. Consider UPS and firmware restore-on-power-loss. A cold boot with no sign-in and an external mobile-data test are release requirements.

## 3. Identity and authorization

- Bootstrap the first admin through a local interactive CLI with hidden password input, only against an initialized empty account DB. No default credentials or registration route. Use Argon2id via argon2-cffi, unique salts and rehash on login. Benchmark 64 MiB, time cost 3, parallelism 1 as a starting point. Bound concurrent hashes. Allow passphrases, reject known compromised/common choices locally, never truncate.
- Normalize email consistently before uniqueness enforcement. Admin-created or reset passwords require change at next sign-in after any existing second factor. Return a limited challenge until all steps succeed. Rate-limit by account and trusted client IP, including enrollment and recovery attempts. Use generic login failures, dummy password verification for unknown accounts and progressive delays. Accept proxy identity headers only from the configured trusted path.
- Generate an opaque 256-bit session token. Persist only its digest, user, timestamps and revocation state. Set `__Host-cc` with Secure, HttpOnly, Path=/, SameSite=Lax, no Domain. Rotate at authentication and privilege changes. Proposed 30-minute idle and 12-hour absolute limits. Background polling must not extend idle time. Revoke on logout, password reset, disablement, deletion or permission change. Recheck active user and grants on each request.
- Browser uses credentials include, exact CORS origin, credentials allowed, Vary: Origin and explicit headers/methods. No wildcard or preview domains. Require exact Origin on mutations including login. Require a session-bound CSRF token in a custom header for authenticated mutations, with a challenge-bound equivalent before full login. Keep tokens in memory. Login accepts JSON only. Public exceptions are narrowly scoped login, challenge completion and data-free preflight. No public metrics, Swagger, schema, health details or password reset.
- Optional TOTP via PyOTP and locally rendered otpauth QR, standard 6 digits, 30 seconds and SHA-1 for authenticator compatibility. Require fresh authentication for enrollment, replacement and disabling. Activate only after confirmation. Encrypt seeds using authenticated encryption with a versioned external key and unique nonce. Enforce small time skew and atomically reject reused time steps. Issue high-entropy recovery codes once, store individual hashes, consume transactionally, notify in activity and revoke old sets on rotation. Protect a separate offline key backup. No external QR service.
- Admin-only Users tab manages accounts, grants, sessions and activity. Require fresh authentication for sensitive changes, especially admin promotion. Prevent removal or disablement of the last active admin even under concurrent changes. Delete by revoking access, removing grants and retiring identity while retaining stable audit references and files under admin control. Never cascade user deletion to objects.

### Permission rules

A regular account has a maximum capability mask (R, W, RW). It starts with no accessible folders until explicitly granted a root. Admin has full access. Effective permission is account mask intersected with the nearest explicit user grant on the folder or an ancestor. An explicit zero blocks inheritance. A deeper grant can intentionally reopen that subtree. Show the resulting access in the admin editor. File permissions derive from the containing folder. No client-provided user IDs for self-scoped requests.

| Operation | R | W | RW |
|---|---|---|---|
| List, search, metadata, preview, stream, download | Yes | No | Yes |
| Create folder, start and commit upload | No | Yes | Yes |
| Rename, trash, restore within allowed scope | No | No | Yes |
| Manage accounts, ACLs, permanent purge | Admin only | Admin only | Admin only |

My Files shows assigned personal roots, Shared Folders shows other explicit entry points. W-only users get an upload destination and opaque new-folder handles, no existing directory contents, counts, recent names, logs or collision probes. Generate a random suffix on all blind submissions before reserving names. Hide unauthorized ancestors in breadcrumbs. Apply authorization before pagination, counts and search. Return indistinguishable 404 for hidden resources. Block non-admin changes to grant roots and operations on folders containing inaccessible or separately protected descendants. Ancestor trash hides descendants even with direct grants. Preserve nested grants for admin review at restore. Recheck at commit and periodically during streams. Already delivered bytes cannot be recalled.
## 4. Proposed schema for Stage 3 review

SQLAlchemy 2, Alembic, local SQLite. Use a patched SQLite runtime including the WAL-reset fix (3.51.3 or newer, or verified fixed backport). Check the runtime loaded by Python. Enable WAL at provisioning, verify on startup, set foreign_keys=ON, busy_timeout=5000 and synchronous=FULL per connection. Monitor checkpoint progress, keep read transactions short and bound writer retries. Schedule schema changes offline after a verified backup. No automatic destructive migration on boot.

| Table | Main columns and invariants |
|---|---|
| users | id, email, email_key unique, password_hash, role, capability_mask, active, must_change, auth_version, created_at, deleted_at |
| sessions, challenges | Separate tables with token_digest unique, user_id FK, purpose or scope, expiry, version, consumed/revoked time, session last interaction and CSRF binding |
| totp_factors, recovery_codes | user_id FK, encrypted seed, nonce, key version, confirmed_at, last_step. Separate per-code hash and used_at |
| nodes | id, parent_id self FK, kind, name, name_key, creator_id, object_id unique nullable, state, revision, created_at, modified_at, trashed_at, trashed_by |
| objects | id, byte_count, sha256, state, verified_at. Derive path from generated id. No file BLOB |
| grants | user_id + folder_id composite PK, mask, entry type, changed_by, changed_at |
| uploads, upload_parts | owner_id, parent_id, name reservation, size, durable offset, status, expires_at, object_id, idempotency key. Unique upload_id + offset, length and SHA-256 per part |
| operations | id, kind, target_id, phase, expected hash and size, retries, timestamps for publish and purge recovery |
| events | id, actor_id, target_id, action, result, bytes, UTC timestamp, request_id, sanitized context |
| jobs, backup_runs | run_id, kind, status, heartbeat, last successful completion, snapshot ID, verification result, sanitized error |

Use a single immutable root. Enforce unique active sibling names on (parent_id, name_key) including pending reservations. Model pending nodes as invisible. Normalize NFC and casefold, reject invalid Windows names, separators, control characters, absolute paths, ADS, trailing spaces/dots and excessive lengths. Validate folder parent, depth and cycles. Use restrictive FKs, check constraints, scoped indexes on parent, grants, expiry, recent events and timestamps. Use recursive CTEs with bounded depth. Optimistic revisions protect concurrent edits. Serialize conflicting checks and mutations with short write transactions. Audit changes in the same commit.

## 5. Transfer and recovery protocol

1. Authorize target, validate declared length, per-user quota, concurrent reservations and free-space floor. Reserve a generated object ID and invisible name in a transaction. Existing readable name conflicts return 409 with explicit rename choice. Never overwrite. Support empty files.
2. Default to sequential 8 MiB raw chunks. Stream smaller buffers to a same-volume exclusive .part file with a per-upload lock. Enforce actual bytes even without Content-Length. Verify part hash, flush and fsync before committing the new offset. Return the durable offset. On duplicate request acknowledge only matching recorded offset, length and hash. Reject gaps. Resume after reauthentication by owner and current permission. Expire abandoned reservations safely.
3. Complete returns 202 and a status resource. A durable local job checks exact length and hashes the full file by streaming. Compare with a client hash when supplied. Run an approved local malware scanner with cloud sample submission disabled. Fail closed in quarantine on error or detection. Never execute, unpack or serve staging data. Use generated paths, protected NTFS directories and reject reparse points. Scan results reduce risk without guaranteeing safety.
4. Persist prepared intent, recheck rights, publish by atomic same-volume rename to a fresh immutable key using no-clobber semantics. Never replace a different existing object. Recheck grant, parent, session and pending revision in the final transaction before marking ready, recording hash and activity. Keep all non-ready states invisible. A database commit and filesystem rename are separate failure points.
5. At startup reconcile recorded operations before writes. Truncate uncommitted tails to durable offsets, quarantine short files, verify published objects before completing valid intents, hold revoked or ambiguous jobs for admin review. Flag missing objects as unavailable. Never delete unexplained files. Repeat reconciliation safely after another interruption.
6. Stream authorized GET/HEAD with length, safe Content-Disposition, nosniff, ETag, single byte ranges, 206 and 416. Stream to a browser file sink where supported, otherwise use native browser download progress. Never buffer a large file into a Blob. Use bounded image previews, a locally bundled patched PDF viewer with active content disabled, and credentialed audio/video range requests. Force attachment for HTML, SVG, unknown or mismatched content. Restrict CSP and framing. No third-party preview URLs.
7. Rename changes metadata only. Trash marks the subtree root and retains bytes. Restore only after checking destination rights, current grants, ancestors and collisions. Require explicit admin confirmation and fresh authentication for permanent purge. Journal deletion, respect active readers and snapshot pins, retry sharing violations and never auto-purge by default.

## 6. REST contract

Base `/api/v1`. Enforce authorization centrally and in the storage service. Use Pydantic strict schemas, UTC ISO timestamps, cursor pagination and allowlisted sorts. Use 201 for creation, 202 for jobs, 204 where empty. Return problem+json with status, code, safe detail, request_id and optional field errors. Document 401, 403, 404, 409, 412, 413, 416, 422, 429, 503 and 507. Disable default public docs, serve admin-gated OpenAPI and locally hosted docs.

| Scope | Routes relative to base |
|---|---|
| Authentication | POST /auth/login, /auth/verify, /auth/change-password, /auth/logout, /auth/reauth. GET /auth/me, /auth/csrf |
| MFA | POST /auth/totp/enroll, /auth/totp/confirm, /auth/totp/disable, /auth/recovery-codes/rotate. Verify accepts one TOTP or recovery code |
| Admin | GET/POST /users, PATCH/DELETE /users/{id}, POST /users/{id}/reset-password, GET/PUT /users/{id}/grants, DELETE /users/{id}/sessions |
| Browse | GET /roots, /nodes?parent=&q=&sort=&cursor=, /nodes/{id}, /recent. POST /folders, PATCH /nodes/{id} with If-Match, DELETE /nodes/{id} to trash |
| Transfer | POST /uploads, GET/DELETE /uploads/{id}, PUT /uploads/{id}/parts/{offset}, POST /uploads/{id}/complete, GET/HEAD /files/{id}/content and /files/{id}/preview |
| Recovery | GET /trash, POST /trash/{id}/restore, DELETE /trash/{id} for admin purge |
| Operations | GET /dashboard, /storage, /heartbeat, /activity, /admin/device, /admin/backups, /admin/jobs |

## 7. Product and monitoring

Keep the seven requested navigation items in order. Put Server Monitoring inside Settings with a dashboard shortcut. Hide User Management for regular accounts. Use white and cool grey surfaces, blue controls, navy dark mode, simple icons, clear focus states, responsive drawer and accessible tables. Store theme preference only. Use one storage summary, recent file table, activity feed and persistent transfer queue. Provide keyboard alternatives to drag-and-drop, retry, cancel, empty, loading and offline states. No fabricated metrics or optimistic success before commit.

- Measure the configured volume via psutil.disk_usage, show total, used, free and percentage including non-CrownCloud bytes. Separately show scoped logical totals. Admin sees physical capacity and all activity. Others see permitted counts, personal transfer activity and quota as applicable.
- Sample hostname, OS, CPU after warm-up, memory, boot time, interface state and counters with psutil and platform APIs. Distinguish machine network traffic from instrumented application transfer bytes. Record server bytes sent separately from client-confirmed completion. Use Windows service status and loopback-only cloudflared readiness metrics. Show SMART only via a trusted available read-only source. Never elevate the API to collect metrics.
- Poll authenticated heartbeat every 15 seconds while visible. Track last successful browser receipt and server timestamp. Retry with jitter up to 60 seconds. Show Connected on fresh success, Reconnecting on transient failure, Disconnected after three misses, Storage unavailable on the corresponding 503, Server error on other backend failures. Handle 401 as sign-in required. Mark cached values stale. An unreachable API cannot diagnose its own outage remotely.
- Rotate structured logs and record login, MFA, permission, transfer, deletion and backup outcomes. Redact secrets, raw bodies and sensitive paths. Monitor disk pressure, scan failures, stale backups, WAL growth and reconciliation failures. Detailed logs are admin-only.

## 8. Backup and restoration

Proposed target of at most 24 hours of data loss requires successful daily backups. Record actual age and measure restore time. A second partition on the same drive is insufficient.

- Nightly and before migration, block purges, take a SQLite online backup, derive a manifest of all committed objects including trash from the snapshot, pin them until verified and copy immutable bytes to a separate physical device. New uploads can continue after the snapshot. Include configuration, migrations, key versions and recovery instructions. Exclude in-flight files and invalidate incomplete jobs at restore.
- Verify SQLite integrity_check, foreign_key_check, manifest counts, sizes and SHA-256. Mark complete only after verification. Keep 7 daily and 4 weekly generations subject to capacity. Protect previous copies from the service account. Rotate an encrypted offline drive off-site for theft, fire and ransomware protection. Keep recovery keys separately offline. No cloud backup.
- Restore drill quarterly and after significant changes. Stop tunnel and writers, preserve the damaged store, restore to clean isolated paths, recover keys, verify manifests, reset pending work, revoke sessions and challenges, review account and grant changes since snapshot, test sign-in, denial, sample downloads and trash restoration. Reopen traffic only after passing. Record elapsed time and rollback location.

## 9. Implementation references

[Windows services](https://learn.microsoft.com/en-us/windows/win32/services/automatically-starting-services) · [Cloudflared on Windows](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/as-a-service/windows/) · [Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) · [Request limits](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/4xx-client-error/error-413/) · [Cloudflare TLS](https://developers.cloudflare.com/ssl/get-started/) · [CORS](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CORS) · [SQLite WAL](https://sqlite.org/wal.html) · [Online backups](https://sqlite.org/backup.html) · [OWASP uploads](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) · [Password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
