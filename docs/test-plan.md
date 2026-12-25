# CrownCloud | Verification & Test Matrix (Stages 3–14)

Every test case below maps directly to a stage pass criterion in `CrownCloud-Coding-Prompt.md`, an invariant in `docs/schema.md`, a policy in `docs/authorization-matrix.md`, and a threat in `docs/threat-model.md`.  
**No fabricated telemetry, no skipped security assertions, no testing against real user files or filling the system drive.**

---

## 1. Stage 3 Design Verification Matrix (Executed Now)

| Test ID | Target | Procedure | Pass Criterion |
|---|---|---|---|
| **S3-DB-01** | `docs/schema.md` DDL | Extract exact SQL from `docs/schema.md`, apply to a fresh on-disk disposable SQLite DB with `WAL`, `foreign_keys=ON`, `synchronous=FULL`, `busy_timeout=5000`. Open a **second connection** and verify `journal_mode=wal` and `foreign_keys=1`. | Zero SQL errors; both connections confirm WAL + FK enforcement; `PRAGMA integrity_check` = `ok`, `PRAGMA foreign_key_check` = 0 rows. |
| **S3-DB-02** | Root & Tree Invariants | Attempt duplicate root (`parent_id IS NULL`), self-parent, attaching child to a file, invalid depth (`depth != parent.depth + 1`), deleting root, and updating root name. | Every invalid mutation rejected with `IntegrityError`. |
| **S3-DB-03** | Active + Pending Name Collisions | Insert active file `report.pdf`; attempt duplicate `report.pdf` (casefolded) as active or pending; trash `report.pdf` and create new active `report.pdf`; attempt restoring old trashed `report.pdf` without rename. | Live collisions rejected by `uq_nodes_parent_name_live`; trashed sibling does not block new creation; restore onto colliding active sibling rejected until renamed. |
| **S3-DB-04** | Blind Folder Creation (`W`-only) | Simulate `W`-only user submitting folder `"Invoices"` twice into a folder already containing `"Invoices"`; server appends `-{8 hex}` before insert. | Both inserts succeed with unique suffixed `name_key`; zero `409` conflicts. |
| **S3-DB-05** | Nested Denial, Reopen & Ancestor Trash | Build `Root -> A(RW) -> B(mask=0) -> C(R) -> D` and run reference recursive CTE from `docs/schema.md`. Then mark `A` trashed and re-run CTE on `C` and `D`. | Before trash: `A=3, B=0, C=1, D=1`. After `A` trashed: `C=0, D=0` while nested grant row `(user, C)` stays preserved. |
| **S3-DB-06** | Last Active Admin & Deleted User | Attempt hard-deleting a user; attempt disabling/demoting/retiring sole active admin; add 2nd admin, retire 1st user while retaining their `nodes`, `objects`, and `events`. | Hard-delete and last-admin demotion aborted by triggers; retired user loses grants/sessions while `nodes`/`objects`/`events` remain intact with `PRAGMA foreign_key_check` = 0. |
| **S3-DB-07** | TOTP, Recovery, Upload Parts & Append-Only Audit | Verify partial unique indexes for 1 active + 1 pending TOTP per user, duplicate `(upload_id, offset)` rejection, `backup_runs` verified check, and `events` UPDATE/DELETE rejection. | Every invariant raises `IntegrityError` on violation. |
| **S3-DB-08** | Migration Rollback | Drop all triggers and tables in documented reverse dependency order and confirm clean empty database (`sqlite_master` empty). | Zero leftover tables, indexes, or triggers; clean re-apply succeeds. |
| **S3-API-01** | `docs/openapi.yaml` Validation | Parse YAML, validate OpenAPI 3.1.0 structure, verify zero unresolved `$ref` pointers, verify 100% route coverage against `CrownCloud-Architecture.md` Section 6, verify all 11 error codes (`401,403,404,409,412,413,416,422,429,503,507`), verify `Cache-Control: private, no-store` header on every response, and validate every JSON example against its JSON Schema (Draft 2020-12). | 0 schema errors, 0 broken refs, 0 missing routes/status codes, 100% example schema conformance. |

---

## 2. Backend Unit, Integration & Concurrency Matrix (Stages 4–5)

Tooling: `pytest`, `httpx` AsyncClient, disposable temporary NTFS directories, real on-disk SQLite (`>= 3.51.3`).

| Test ID | Domain | Scenarios & Negative Cases | Expected Outcome |
|---|---|---|---|
| **S4-01** | Config & Boot | Production config with `example.com`, wildcard CORS, non-loopback `CC_BIND_HOST`, SQLite `< 3.51.3`, or mismatched volume sentinel. | Startup fails closed with clear non-secret error. |
| **S4-02** | CLI & Migrations | `cc init-store` on empty dir; `cc bootstrap-admin` with hidden prompt (rejects second run on non-empty DB); Alembic `upgrade head -> downgrade base -> upgrade head` on disposable DB copy. | Clean init, first admin created, rollback verified, restart preserves state. |
| **S5-01** | Auth & Timing | Valid login, wrong password, unknown email, disabled user, deleted user; non-JSON `application/x-www-form-urlencoded` login; breached password rejection. | Unknown/wrong/disabled all return identical `401 invalid_credentials`; non-JSON rejected; dummy Argon2id runs on unknown user. |
| **S5-02** | Challenge & MFA | User with TOTP + `must_change=1` must pass `/auth/verify` before `/auth/change-password`; replay same 6-digit TOTP in same 30s window; reuse recovery code (sequential & concurrent); fresh-auth expiry (>300s) blocks TOTP enroll/disable. | Replay rejected (`401`); recovery code works strictly once; stale session gets `403 reauth_required`. |
| **S5-03** | Sessions, CSRF & Origin | Logout revokes cookie; idle timeout expires after `CC_SESSION_IDLE_SECONDS`; `GET /heartbeat` does **not** extend idle timer; missing/wrong `Origin` on `POST /auth/login` or mutations -> `403`; wrong/missing `X-CSRF-Token` -> `403`; privilege/grant change revokes existing session immediately. | All negative cases fail closed with `401`/`403`; zero cache headers missing (`Cache-Control: private, no-store`). |
| **S5-04** | ACLs & Anti-Enumeration | Regular user with 0 grants; `R` attempting folder create/upload/rename/trash (`403`); `W` attempting list/get/recent/trash/download (`404`/`403` root only); `W` blind upload onto existing filename (succeeds with random suffix, never `409`); `RW` attempting rename/trash on grant root or folder containing `mask=0` / other-user shared descendant (`403 protected_subtree`, no leaked names); breadcrumb stripping above `mask=0`. | Zero existence leaks; counts/search/pagination exclude hidden and pending items. |
| **S5-05** | Concurrency & Contention | Two simultaneous requests attempting to demote/disable the last 2 active admins; concurrent `PATCH /nodes/{id}` with same `If-Match`; concurrent uploads racing on same `(parent_id, name_key)`; concurrent SQLite writers under WAL. | Exactly 1 admin demotion succeeds and 1 fails `409 last_active_admin`; 1 rename succeeds and 1 gets `412`; 1 upload reserves name and 1 gets `409`; zero `database is locked` uncaught 500s. |
| **S5-06** | Transfers, Scanner & Previews | Duplicate part retry with identical vs mismatched SHA-256; out-of-order gap offset (`409`); missing `Content-Length` oversize stream (`413`); scanner detection / timeout / missing binary (quarantines & deletes pending node); `Range` `206` & multi-range `416`; HTML/SVG/mismatched MIME preview forced to `Content-Disposition: attachment` + `nosniff`. | All integrity and fail-closed checks pass. |
| **S5-07** | Trash, Restore & Purge | Trash parent hiding directly granted child; admin reviews preserved nested grants; restore onto name collision (`409`) and restore with `new_name` (`200`); non-admin purge (`403`); admin purge blocked during active backup pin (`409`); admin purge with fresh auth + confirm succeeds (`202`). | All state transitions and audit rows verified. |
| **S5-08** | Windows Names & Audit | Fuzz `names.py` with `CON`, `NUL.txt`, `a:ads`, `foo.`, `foo `, `../x`, `\x00`, bidi override, NFC/NFD equivalents (`café`). Verify log redaction of passwords, cookies, TOTP secrets, and Windows paths. | 100% invalid names rejected (`422`); NFC/NFD treated as same `name_key`; zero secret leaks in logs. |

---

## 3. Frontend, Integration & Multi-Account E2E Matrix (Stages 6–8)

| Stage | Suite | Coverage & Pass Criteria |
|---|---|---|
| **Stage 6** | Vitest + Testing Library | All 7 nav items in exact order (`Dashboard`, `My Files`, `Shared Folders`, `Recent Files`, `Trash`, `User Management` [admin only], `Settings` with Server Monitoring); MFA QR local rendering & recovery code one-time display; accessible keyboard dialogs & drag-and-drop alternatives; transfer queue progress/cancel/retry; sorting, search, breadcrumbs, error states; phone (360px), tablet (768px), desktop (1440px) in Light & Dark themes; theme-only `localStorage` usage (zero tokens). |
| **Stage 7** | Live Local HTTPS Integration | Generate typed TS client from `docs/openapi.yaml` and verify zero drift; run against real local backend over trusted dev HTTPS; verify exact CORS, preflight, `F5` reload CSRF re-hydration (`GET /auth/csrf`), interrupted XHR uploads, logout TanStack Query cache wipe, and real `psutil` disk telemetry. |
| **Stage 8** | Playwright Multi-Account E2E | Provision 5 disposable accounts: **Admin**, **Reader (`R`)**, **Blind Uploader (`W`)**, **Editor (`RW`)**, and **Disabled**. Verify across isolated browser contexts: hidden descendants never appear in DOM/API, shared roots route cleanly, counts exclude hidden items, stale tabs invalidate cleanly on `401`/logout, previews sandbox PDFs and force download for SVG/HTML, trash restore & activity feed match role scope. |

---

## 4. Large-File, Fault-Injection & Recovery Matrix (Stage 9)

Execute on disposable test storage with sufficient capacity (**never** fill the system drive `C:\`):

| Test ID | Scenario | Recorded Metrics & Pass Criteria |
|---|---|---|
| **S9-01** | Boundary File Sizes | `0 B`, `CC_CHUNK_BYTES - 1` (`8,388,607 B`), `CC_CHUNK_BYTES` (`8,388,608 B`), `CC_CHUNK_BYTES + 1` (`8,388,609 B`), configured `CC_MAX_FILE_BYTES`, and `CC_MAX_FILE_BYTES + 1` (`413`). Verify exact SHA-256 round-trip equality on download for all valid sizes. |
| **S9-02** | Multi-GiB Streaming Transfer | Upload & download `>= 2 GiB` file on test volume. Record **peak backend RSS memory** (must remain flat/bounded, e.g., `< 256 MiB`, proving zero full-file buffering), elapsed duration, throughput, and end-to-end SHA-256 match. |
| **S9-03** | Interruptions & Part Retries | Kill network mid-chunk, repeat already-committed part (idempotent `200 duplicate_ack: true`), resume after fresh re-authentication, verify truncated uncommitted tail recovery on server restart. |
| **S9-04** | Crash During Publication | Inject interruption after `operations.phase = 'prepared'` (before rename AND after rename before final DB commit); restart server -> startup reconciliation finishes valid publish idempotently without data loss or duplicate nodes, and holds grant-revoked publish in `needs_review`. |
| **S9-05** | Missing Storage & Low Space | Simulate offline objects volume (`503 storage_unavailable`, `/admin/device` stays up, zero metadata marked deleted) and simulated low free space below `CC_MIN_FREE_BYTES` (`507 insufficient_storage`). |
| **S9-06** | Backup & Clean Restore Drill | Run `backup.ps1` to isolated backup target -> verify `integrity_check`, `foreign_key_check`, and SHA-256 manifest -> restore into a brand-new clean directory -> verify pending jobs invalidated, all sessions/challenges revoked, login/denial/download/trash restore pass, and record measured RTO. |

---

## 5. Windows Host, Deployment & Remote Acceptance Matrix (Stages 10–14)

| Stage | Suite | Pass Criteria |
|---|---|---|
| **Stage 10** | Read-Only Windows Preflight (`ops/windows/preflight.ps1`) | Verify NTFS volume GUIDs (`C:`/`P:`/data/backup), confirm backup target is a **separate physical disk** (`Get-Disk` + `Get-Partition`), free space headroom, service/directory ACLs, local scanner cloud-submission disabled, Ethernet/all-users Wi-Fi profile, Modern Standby (S0) AC sleep = Never, NTP clock sync, and BitLocker pre-login data volume availability without removing Windows login protection. |
| **Stage 11** | Windows Service Lifecycle | Idempotent WinSW + `cloudflared` install under separate least-privilege accounts; cold boot **without interactive Windows login**; delayed network startup recovery; missing storage fail-closed; `uninstall-services.ps1` removes services cleanly while preserving `state/` and `objects/`. |
| **Stage 12** | Vercel Frontend Deploy | Root `frontend`, `npm run build`, output `dist`, SPA deep-link fallback, security headers active, zero secrets in `dist/`, preview domains excluded from production `CC_UI_ORIGIN`. |
| **Stage 13** | Named Tunnel & Sibling Hosts | `drive.<domain>` + `api.<domain>` connected via named tunnel; confirm `__Host-cc` flags (`Secure; HttpOnly; Path=/; SameSite=Lax`, no `Domain`), `Cache-Control: private, no-store` on `200`/`206`/`4xx`/`5xx`, zero traffic via Vercel, authenticated heartbeat & recovery operational. |
| **Stage 14** | Remote Mobile-Network Acceptance | Run `ops/checks/verify-remote.ps1` from external cellular network: anonymous access denied (`401`), permissions survive host restart, unrelated `Origin` rejected (`403`), logs redact secrets, remote upload/download SHA-256 matches, backup restores cleanly, rollback steps documented. |
