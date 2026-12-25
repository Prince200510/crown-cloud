# CrownCloud | Authorization Matrix & Access Policy (Stage 3)

Enforcement: **Dual-layer** — centralized FastAPI authorization dependency (`app/security/policy.py` + `app/api/dependencies.py`) **and** re-enforced inside the storage/repository transaction boundary (`app/storage/`). UI hiding is cosmetic only and never trusted for access control.

---

## 1. Identity, Roles & Capability Masks

| Role | `capability_mask` | Scope | Notes |
|---|---|---|---|
| `admin` | `3` (`RW`, DB-enforced) | Full system & all folders/files | Bypasses folder grants; still bound by active status, fresh-auth checks, backup purge pins, and last-active-admin invariant. |
| `user` (`R`) | `1` (`R`) | Explicitly granted folders/subtrees | Read-only. Starts with zero access until granted a folder root. |
| `user` (`W`) | `2` (`W`) | Explicitly granted upload destinations | Blind dropbox uploader. Zero visibility into existing contents, counts, names, or conflicts. |
| `user` (`RW`) | `3` (`RW`) | Explicitly granted folders/subtrees | Read + write + rename/trash/restore within allowed non-protected scope. |
| `disabled` / `deleted` | Any / `0` | None | `active = 0` or `deleted_at IS NOT NULL` immediately invalidates all requests (`401`) on next check. |

### Effective Permission Rule (Regular Users)
For any target node `N` (where `F = N` if `N` is a folder, else `F = N.parent_id`):
1. Re-fetch `users` row from DB on **every request**: require `active = 1`, `deleted_at IS NULL`, `must_change = 0`, and `session.auth_version == user.auth_version`.
2. Walk ancestors from `F` up to root (`depth <= 64`).
3. If **any** node in `[N, ..., root]` has `state != 'active'` -> `effective_mask = 0` (for normal browse/transfer operations; see Section 4 for Trash).
4. Find the nearest ancestor (smallest `hop >= 0`) having a row in `grants(user_id, folder_id)`.
   - If none exists -> `effective_mask = 0`.
   - If found -> `effective_mask = user.capability_mask & grant.mask`.
5. Bit checks:
   - `can_read   = (effective_mask & 1) != 0`
   - `can_write  = (effective_mask & 2) != 0`
   - `can_modify = (effective_mask == 3)` (rename, trash, restore within allowed scope)

---

## 2. Anti-Enumeration & Error Status Rules (401 vs 403 vs 404)

| Condition | HTTP Status | Rationale |
|---|---|---|
| Missing, expired, revoked, idle-timed-out, or `auth_version`-mismatched session cookie; disabled/deleted user | `401 Unauthorized` | Client must re-authenticate; clears client caches. |
| Missing/mismatched `Origin` or invalid `X-CSRF-Token` | `403 Forbidden` | CSRF / cross-origin protection (`code: "csrf_failed"` / `"origin_forbidden"`). |
| Non-admin calling admin-only route (`/users*`, `/admin/*`, `DELETE /trash/{id}`) | `403 Forbidden` | Role boundary (`code: "admin_required"`). |
| Missing fresh authentication (`reauth_at` older than 300s) on sensitive mutation | `403 Forbidden` | Step-up required (`code: "reauth_required"`). |
| User has **`effective_mask == 0`** (no grant, explicit `mask=0` denial, trashed ancestor, pending node, or nonexistent ID) | **`404 Not Found`** | **Indistinguishable 404** prevents existence oracles for hidden folders/files. |
| **`W`-only** user attempting read, metadata, rename, trash, download, or preview on **any** node ID (existing or nonexistent) | **`404 Not Found`** | Prevents probing child UUIDs inside a blind upload destination. Exception: `GET /nodes?parent={explicit_W_grant_root}` returns `403` because the user already knows that grant root from `GET /roots`; any non-root ID returns `404`. |
| **`R`-only** user attempting write (`POST /folders`, `POST /uploads`, `PATCH /nodes/{id}`, `DELETE /nodes/{id}`) on a folder/file they CAN read | `403 Forbidden` | User already has read visibility of the target; clearly lacks write/modify permission (`code: "permission_denied"`). |
| **`RW`** user attempting rename/trash on a **grant root** or folder with **inaccessible / separately protected descendants** | `403 Forbidden` | Returns generic `code: "grant_root_protected"` or `code: "protected_subtree"` with **no** hidden descendant names, IDs, or counts. |
| **`W`-only** user uploading or creating folder with a name that matches an existing sibling | **`201 Created`** (never `409`) | Server injects `-{8 hex}` CSPRNG suffix before reserving name, eliminating collision probes. |
| **`RW`/Admin** user creating folder, starting upload, or renaming/restoring onto a live `(parent_id, name_key)` | `409 Conflict` | `code: "name_conflict"` (identical whether colliding node is `active` or `pending`). |

---

## 3. Navigation, Entry Points & Scoped Visibility

| UI Nav Item (Fixed Order) | Admin | `RW` User | `R` User | `W` User |
|---|---|---|---|---|
| 1. **Dashboard** | Physical disk + logical totals + all recent activity + monitoring shortcut | Personal quota + permitted counts + own activity | Permitted counts + own read activity | Upload dropbox roots + own upload queue status ONLY (no counts/existing names) |
| 2. **My Files** | All folders from root | Explicit `entry_type='personal'` roots (`effective_mask > 0`) | Explicit `entry_type='personal'` roots (`effective_mask = R`) | Explicit `entry_type='personal'` dropbox roots (`effective_mask = W`; upload/create-folder UI only, no listing) |
| 3. **Shared Folders** | All folders / shared overview | Explicit `entry_type='shared'` roots (`effective_mask > 0`) | Explicit `entry_type='shared'` roots (`effective_mask = R`) | Explicit `entry_type='shared'` dropbox roots (`effective_mask = W`; upload/create-folder UI only) |
| 4. **Recent Files** | All active files by `modified_at` | Active files where `can_read` (auth applied before pagination) | Active files where `can_read` | `403` / empty state ("Read permission required") |
| 5. **Trash** | All trashed subtree roots + nested grant review + purge | Trashed roots where active parent has `effective_mask = RW` and no protected descendants | `403` / hidden | `403` / hidden |
| 6. **User Management** | Visible (Accounts, Grants, Effective Preview, Sessions, Activity) | Hidden (`403` on API) | Hidden (`403` on API) | Hidden (`403` on API) |
| 7. **Settings** (incl. Server Monitoring) | Profile, MFA, Password, Theme + Full Server Monitoring (`device`, `backups`, `jobs`) | Profile, MFA, Password, Theme + Personal Storage/Connection status | Profile, MFA, Password, Theme + Connection status | Profile, MFA, Password, Theme + Connection status |

### Breadcrumbs, Counts & Search Rules
- **Breadcrumbs**: Walk upward from the requested node and stop immediately before the first ancestor where `effective_mask & 1 == 0` (or at the synthetic root for admin). Unauthorized ancestors are never returned.
- **Counts & Pagination**: Authorization CTE filters out `mask = 0` subtrees, `pending` nodes, and `trashed` subtrees **before** applying `LIMIT`, cursor pagination, folder `child_count`, or `GET /nodes?q=...` search matching.
- **Client-provided user IDs**: Self-scoped routes (`/auth/me`, `/roots`, `/nodes`, `/uploads`, `/dashboard`, `/storage`, `/activity`) derive the acting user exclusively from the verified session cookie. Any client-supplied `user_id` is ignored or rejected (`422` via Pydantic `extra="forbid"`).

---

## 4. Complete Endpoint × Role Authorization Matrix

Legend:
- **Allow**: Permitted (subject to resource ACL and active-chain rules).
- **Allow (Scope)**: Permitted only within user's authorized scope / ownership.
- **Fresh Auth**: Requires `sessions.reauth_at` within `CC_REAUTH_WINDOW_SECONDS` (default 300s).
- **CSRF + Origin**: Requires exact `CC_UI_ORIGIN` and valid `X-CSRF-Token`.

| Method & Route (under `/api/v1`) | Public / Challenge | Admin | User `RW` | User `R` | User `W` | CSRF + Origin | Fresh Auth | Key Resource Invariants |
|---|---|---|---|---|---|---|---|---|
| `POST /auth/login` | Public (exact `Origin`) | Public | Public | Public | Public | Origin only | No | JSON only; dummy Argon2id on unknown email; rate-limited. |
| `POST /auth/verify` | Challenge (`mfa_verify`) | — | — | — | — | Challenge CSRF + Origin | No | Atomic TOTP step advance or single-use recovery code. |
| `POST /auth/change-password` | Challenge (`password_change`) or Full Session | Allow | Allow | Allow | Allow | CSRF + Origin | Current pw (if full session) | Blocks common passwords; rotates `auth_version` & sessions. |
| `POST /auth/logout` | Full Session | Allow | Allow | Allow | Allow | CSRF + Origin | No | Revokes current session; clears `__Host-cc`. |
| `POST /auth/reauth` | Full Session | Allow | Allow | Allow | Allow | CSRF + Origin | Re-verifies password (+TOTP if enabled) | Rotates session cookie & refreshes `reauth_at`. |
| `GET /auth/me` | Full Session | Allow | Allow | Allow | Allow | No | No | Returns self profile, role, `capability_mask`, MFA status. |
| `GET /auth/csrf` | Full Session | Allow | Allow | Allow | Allow | No | No | Re-hydrates session-bound in-memory CSRF token on page reload. |
| `POST /auth/totp/enroll` | Denied (`401`) | Allow | Allow | Allow | Allow | CSRF + Origin | **Yes** | Creates `pending` factor; returns local `otpauth://` URI only. |
| `POST /auth/totp/confirm` | Denied (`401`) | Allow | Allow | Allow | Allow | CSRF + Origin | **Yes** | Verifies code, activates factor, disables prior factor, issues recovery codes once. |
| `POST /auth/totp/disable` | Denied (`401`) | Allow | Allow | Allow | Allow | CSRF + Origin | **Yes** | Disables active TOTP + revokes recovery codes; increments `auth_version`. |
| `POST /auth/recovery-codes/rotate` | Denied (`401`) | Allow | Allow | Allow | Allow | CSRF + Origin | **Yes** | Requires active TOTP; revokes old batch; returns new codes once. |
| `GET /users` | `401` | Allow | `403` | `403` | `403` | No | No | Lists active/disabled/retired accounts (admin only). |
| `POST /users` | `401` | Allow | `403` | `403` | `403` | CSRF + Origin | **Yes** (if `role=admin`) | Forces `must_change=1`; never sets default password. |
| `PATCH /users/{id}` | `401` | Allow | `403` | `403` | `403` | CSRF + Origin | **Yes** (role/active change) | DB trigger blocks demoting/disabling last active admin; revokes sessions on privilege/active change. |
| `DELETE /users/{id}` | `401` | Allow | `403` | `403` | `403` | CSRF + Origin | **Yes** | Soft-retires user; removes grants; retains files/audit; protects last active admin. |
| `POST /users/{id}/reset-password` | `401` | Allow | `403` | `403` | `403` | CSRF + Origin | **Yes** | Sets temporary password with `must_change=1`; revokes all user sessions & challenges. |
| `GET /users/{id}/grants` | `401` | Allow | `403` | `403` | `403` | No | No | Returns explicit grants AND computed effective permissions for admin editor. |
| `PUT /users/{id}/grants` | `401` | Allow | `403` | `403` | `403` | CSRF + Origin | **Yes** | Replaces/updates user grants on non-root folders; bumps `auth_version` + revokes user sessions. |
| `GET /users/{id}/sessions` | `401` | Allow | `403` | `403` | `403` | No | No | Lists metadata (`id`, timestamps, IP); never exposes `token_digest`. |
| `DELETE /users/{id}/sessions` | `401` | Allow | `403` | `403` | `403` | CSRF + Origin | **Yes** | Revokes all active sessions & challenges for target user. |
| `GET /roots` | `401` | Allow (all top folders) | Allow (Scope) | Allow (Scope) | Allow (Scope, no counts) | No | No | Splits `personal` vs `shared`; hides roots with trashed ancestors. |
| `GET /nodes` | `401` | Allow | Allow (Scope) | Allow (Scope) | `403` (root) / `404` (other) | No | No | Filters unauthorized/denied/pending/trashed BEFORE pagination & search. |
| `GET /nodes/{id}` | `401` | Allow | Allow (Scope) | Allow (Scope) | `404` | No | No | Indistinguishable `404` if unauthorized, denied, pending, or trashed; trimmed breadcrumbs. |
| `GET /recent` | `401` | Allow | Allow (Scope) | Allow (Scope) | `403` | No | No | Readable active files only; excludes `W`-only scopes. |
| `POST /folders` | `401` | Allow | Allow (Scope) | `403` (if parent readable) / `404` | Allow (Blind suffix) | CSRF + Origin | No | Blind `W`-only appends random suffix & never returns `409`. |
| `PATCH /nodes/{id}` | `401` | Allow | Allow (Non-root, unprotected) | `403` (if readable) / `404` | `404` | CSRF + Origin | No | Requires `If-Match` revision (`412` on mismatch); blocks non-admin on grant roots / protected subtrees. |
| `DELETE /nodes/{id}` | `401` | Allow | Allow (Non-root, unprotected) | `403` (if readable) / `404` | `404` | CSRF + Origin | No | Soft-trash only; blocks non-admin on grant roots / protected subtrees / active uploads. |
| `POST /uploads` | `401` | Allow | Allow (Scope) | `403` (if parent readable) / `404` | Allow (Blind suffix) | CSRF + Origin | No | Checks quota, concurrent limit, free-space floor (`507`), `Idempotency-Key`. |
| `GET /uploads/{id}` | `401` | Allow (any) | Allow (Owner only) | `404` | Allow (Owner only) | No | No | Returns status & `durable_offset`; non-owner non-admin gets `404`. |
| `DELETE /uploads/{id}` | `401` | Allow (any) | Allow (Owner only) | `404` | Allow (Owner only) | CSRF + Origin | No | Cancels non-completed upload, removes staging file & pending node. |
| `PUT /uploads/{id}/parts/{offset}` | `401` | Allow (Owner) | Allow (Owner + live `W`) | `404` | Allow (Owner + live `W`) | CSRF + Origin | No | Rechecks owner & current `W` permission on every part (supports resume after reauth). |
| `POST /uploads/{id}/complete` | `401` | Allow (Owner) | Allow (Owner + live `W`) | `404` | Allow (Owner + live `W`) | CSRF + Origin | No | Returns `202`; triggers async hash + local malware scan + atomic publish. |
| `GET`/`HEAD /files/{id}/content` | `401` | Allow | Allow (Scope) | Allow (Scope) | `404` | No | No | Rechecks permission periodically during stream; single byte ranges (`206`/`416`). |
| `GET`/`HEAD /files/{id}/preview` | `401` | Allow | Allow (Scope) | Allow (Scope) | `404` | No | No | Safe MIME allowlist; forces attachment on HTML/SVG/unknown/mismatched types. |
| `GET /trash` | `401` | Allow (All + nested grants) | Allow (Active `RW` parent, unprotected) | `403` | `403` | No | No | Never lists descendants of trashed ancestors separately; never leaks hidden nested grants to non-admin. |
| `POST /trash/{id}/restore` | `401` | Allow | Allow (Active `RW` parent, unprotected) | `403` | `403` | CSRF + Origin | No | Rechecks destination grants, active ancestors, and `(parent_id, name_key)` collisions (`409`). |
| `DELETE /trash/{id}` | `401` | Allow | `403` | `403` | `403` | CSRF + Origin | **Yes** + explicit confirm | Permanent purge; blocked (`409`) while backup snapshot pins objects. |
| `GET /dashboard` | `401` | Full summary | Scoped summary | Scoped summary | Dropboxes + own uploads | No | No | Zero fabricated metrics; scoped counts only. |
| `GET /storage` | `401` | Physical volume + logical | Logical + personal quota | Logical + personal quota | Personal quota + own bytes | No | No | Physical host disk total/free is admin-only. |
| `GET /heartbeat` | `401` | Allow | Allow | Allow | Allow | No | No | **Does NOT extend `last_interaction_at`**. Returns `503` on volume outage. |
| `GET /activity` | `401` | All events (filterable) | Self-initiated readable events | Self-initiated readable events | Own upload completions/failures only | No | No | Detailed context/logs are admin-only; never reveals hidden paths/names. |
| `GET /admin/device` | `401` | Allow | `403` | `403` | `403` | No | No | Hostname, OS, CPU, RAM, boot time, NIC counters vs app transfer bytes, WinSW/cloudflared readiness, read-only SMART if available. |
| `GET /admin/backups` | `401` | Allow | `403` | `403` | `403` | No | No | `backup_runs` history, last verified age, verification flags. |
| `GET /admin/jobs` | `401` | Allow | `403` | `403` | `403` | No | No | Background jobs & `needs_review` reconciliation items. |

---

## 5. Edge-Case Verification Walkthroughs

1. **Grant Revocation Mid-Upload**: User starts upload with `RW`, uploads part 0, admin changes grant to `R` (or `mask=0`, or deletes user) -> `auth_version` increments -> user's next `PUT /parts` fails `401` (session revoked); even if user re-authenticates, `PUT /parts` and `POST /complete` recheck live grant -> `404` / `403`, and the publish worker's final transaction rejects publication and moves upload to `needs_review` / `failed` without ever making the pending node `active`.
2. **Grant Revocation Mid-Download**: User begins downloading a 2 GiB file. Admin revokes grant or disables user -> periodic check every 16 MiB / 15s detects revoked session or `effective_mask & 1 == 0` -> server immediately closes the HTTP stream and logs `file.download_aborted`. (Already transmitted bytes cannot be recalled — documented in `threat-model.md`.)
3. **Nested Denial + Reopen**: `A (RW)` -> `B (mask=0)` -> `C (R)` -> `D (inherited R)`.
   - Listing `A` hides `B` and excludes `B` from `child_count`.
   - `GET /nodes/{B}` -> `404`.
   - `GET /roots` includes both `A` and `C`.
   - `GET /nodes/{D}` returns breadcrumbs `[C, D]` (stopping at unreadable `B`).
   - `DELETE /nodes/{A}` by user -> `403 grant_root_protected`.
   - `DELETE /nodes/{X}` (non-root folder between `A` and `B`) by user -> `403 protected_subtree` (no mention of `B` or `C`).
4. **Ancestor Trash Over Direct Grant**: Admin trashes `A` while user has direct `RW` grant on `A/Sub`.
   - `GET /roots` omits `A/Sub` (inactive ancestor `A`).
   - `GET /nodes/{Sub}` -> `404`.
   - `GET /trash` for user omits both `A` and `A/Sub`.
   - `GET /trash` for admin shows `A` along with preserved nested grant metadata (`user -> A/Sub (RW)`) for review before restoring `A`.
