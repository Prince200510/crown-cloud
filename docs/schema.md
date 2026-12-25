# CrownCloud | Database Design & Schema Specification (Stage 3)

Engine: **SQLite >= 3.51.3** (WAL-reset corruption fix mandatory; verified on startup) • ORM/Migrations: **SQLAlchemy 2 + Alembic** • Storage: **Local NTFS only** (never SMB/sync folders).

> **Observed Local Runtime Gap (DEV-01):** Local CPython 3.13.6 currently ships SQLite `3.50.4`. Stage 3 DDL and constraint tests run against disposable local SQLite for logical verification; Stage 4 **must** provision SQLite `>= 3.51.3` and enforce a hard startup version guard (`sqlite3.sqlite_version_info >= (3, 51, 3)`).

---

## 1. SQLite Runtime, PRAGMA & Concurrency Contract

### Provisioning (One-Time `cc init-store`)
```sql
PRAGMA journal_mode = WAL;
PRAGMA page_size = 4096;
PRAGMA auto_vacuum = INCREMENTAL;
```

### Per-Connection Startup PRAGMAs (Enforced on Every SQLAlchemy Connection Checkout)
```sql
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
PRAGMA synchronous = FULL;
PRAGMA temp_store = MEMORY;
```
And on application boot (fail closed if any assertion fails):
1. Verify `sqlite3.sqlite_version_info >= (3, 51, 3)`.
2. Verify `PRAGMA journal_mode` returns `'wal'` (never silently switch modes at runtime).
3. Verify `PRAGMA foreign_keys` returns `1`.
4. Verify `store_metadata.store_uuid` matches the on-disk sentinel file on `CC_STORAGE_ROOT`.

### Transaction & Contention Rules
- **Single Uvicorn worker** serializes Python-level async work, while SQLite `BEGIN IMMEDIATE` serializes conflicting write transactions (last-active-admin mutations, name reservation, TOTP replay check, recovery-code consumption, publish/restore/trash).
- **Short transactions only**: NEVER hold a SQLite write transaction open during Argon2id hashing, chunk disk I/O, SHA-256 streaming, or malware scanning.
- **Bounded writer retries**: Retry `SQLITE_BUSY` up to 3 times with jittered backoff (50–250 ms) inside idempotent repository boundaries.
- **WAL checkpoint monitoring**: Periodic `wal_checkpoint` job runs `PRAGMA wal_checkpoint(PASSIVE)` and alerts admin if `-wal` exceeds 64 MiB.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    store_metadata {
        int id PK
        text store_uuid
        text volume_guid
        text purge_blocked_by_backup_run_id FK
    }
    users {
        text id PK
        text email
        text email_key UK
        text password_hash
        text role
        int capability_mask
        int quota_bytes
        int active
        int must_change
        int auth_version
        text deleted_at
    }
    sessions {
        text id PK
        blob token_digest UK
        text user_id FK
        int auth_version
        blob csrf_nonce
        text last_interaction_at
        text reauth_at
        text idle_expires_at
        text absolute_expires_at
        text revoked_at
    }
    challenges {
        text id PK
        blob token_digest UK
        text user_id FK
        text purpose
        int mfa_completed
        int auth_version
        blob csrf_nonce
        text expires_at
        text consumed_at
        text revoked_at
    }
    totp_factors {
        text id PK
        text user_id FK
        blob encrypted_seed
        blob nonce
        int key_version
        text status
        int last_used_step
    }
    recovery_codes {
        text id PK
        text user_id FK
        text batch_id
        text code_prefix
        text code_hash
        text used_at
        text revoked_at
    }
    nodes {
        text id PK
        text parent_id FK
        text kind
        text name
        text name_key
        text creator_id FK
        text object_id UK,FK
        text state
        int revision
        int depth
        text trashed_at
        text trashed_by FK
    }
    objects {
        text id PK
        int byte_count
        text sha256
        text detected_mime
        text state
        text verified_at
    }
    grants {
        text user_id PK,FK
        text folder_id PK,FK
        int mask
        text entry_type
        text changed_by FK
        text changed_at
    }
    uploads {
        text id PK
        text owner_id FK
        text parent_id FK
        text node_id UK,FK
        text object_id UK,FK
        text reserved_name
        text reserved_name_key
        int blind_submission
        int declared_size
        int chunk_size
        int durable_offset
        text status
        text idempotency_key
        text expires_at
    }
    upload_parts {
        text upload_id PK,FK
        int offset PK
        int byte_length
        text sha256
    }
    operations {
        text id PK
        text kind
        text target_id
        text phase
        text expected_sha256
        int expected_bytes
        int retries
    }
    events {
        int seq PK
        text id UK
        text actor_id FK
        text target_type
        text target_id
        text action
        text result
        int bytes
        text occurred_at
        text request_id
    }
    jobs {
        text run_id PK
        text kind
        text target_id
        text status
        text heartbeat_at
        text last_success_at
    }
    backup_runs {
        text run_id PK
        text job_run_id FK
        text retention_tier
        text status
        text snapshot_id UK
        int sqlite_integrity_ok
        int sqlite_fk_ok
        int manifest_verified
    }
    auth_rate_limits {
        text scope PK
        text bucket_key PK
        int failure_count
        text window_started_at
        text locked_until
    }

    users ||--o{ sessions : owns
    users ||--o{ challenges : owns
    users ||--o{ totp_factors : configures
    users ||--o{ recovery_codes : issued
    users ||--o{ grants : receives
    users ||--o{ nodes : creates
    users ||--o{ uploads : initiates
    users ||--o{ events : triggers
    nodes ||--o{ nodes : parent_of
    nodes ||--o| objects : references
    nodes ||--o{ grants : target_folder
    nodes ||--o{ uploads : target_parent
    uploads ||--o{ upload_parts : chunks
    objects ||--o| uploads : staged_by
    jobs ||--o{ backup_runs : executes
    backup_runs ||--o| store_metadata : blocks_purge
```

---

## 3. Canonical SQLite DDL (Authoritative Stage 3 Schema)

> Every table uses `STRICT` mode (SQLite >= 3.37) to reject implicit type coercion bugs. All timestamps are UTC ISO-8601 strings formatted `YYYY-MM-DDTHH:MM:SS.ffffffZ` so lexicographical ordering matches chronological ordering. All `ON DELETE` clauses are `RESTRICT` — **no cascading deletes** from `users` to `nodes` or `objects`.

```sql
-- ============================================================================
-- CrownCloud v1 Canonical Schema (SQLite >= 3.51.3, WAL, STRICT, FK=ON)
-- ============================================================================

CREATE TABLE users (
    id              TEXT PRIMARY KEY,
    email           TEXT NOT NULL CHECK (length(email) BETWEEN 3 AND 320),
    email_key       TEXT NOT NULL UNIQUE CHECK (length(email_key) BETWEEN 3 AND 380),
    password_hash   TEXT NOT NULL CHECK (length(password_hash) >= 8),
    role            TEXT NOT NULL CHECK (role IN ('admin', 'user')),
    capability_mask INTEGER NOT NULL CHECK (capability_mask IN (0, 1, 2, 3)),
    quota_bytes     INTEGER NULL CHECK (quota_bytes IS NULL OR quota_bytes >= 0),
    active          INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    must_change     INTEGER NOT NULL DEFAULT 0 CHECK (must_change IN (0, 1)),
    auth_version    INTEGER NOT NULL DEFAULT 1 CHECK (auth_version >= 1),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    deleted_at      TEXT NULL,
    CHECK (role != 'admin' OR capability_mask = 3),
    CHECK (
        deleted_at IS NULL
        OR (active = 0 AND role = 'user' AND capability_mask = 0 AND password_hash = '!deleted')
    )
) STRICT;

CREATE INDEX idx_users_active_role ON users (role, active) WHERE deleted_at IS NULL;

CREATE TABLE sessions (
    id                  TEXT PRIMARY KEY,
    token_digest        BLOB NOT NULL UNIQUE CHECK (length(token_digest) = 32),
    user_id             TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    auth_version        INTEGER NOT NULL CHECK (auth_version >= 1),
    csrf_nonce          BLOB NOT NULL CHECK (length(csrf_nonce) = 32),
    created_at          TEXT NOT NULL,
    last_interaction_at TEXT NOT NULL,
    reauth_at           TEXT NOT NULL,
    idle_expires_at     TEXT NOT NULL,
    absolute_expires_at TEXT NOT NULL,
    revoked_at          TEXT NULL,
    revoked_reason      TEXT NULL,
    created_ip          TEXT NULL,
    user_agent_hash     TEXT NULL,
    CHECK (absolute_expires_at >= created_at),
    CHECK (idle_expires_at >= last_interaction_at),
    CHECK (reauth_at >= created_at)
) STRICT;

CREATE INDEX idx_sessions_user_live ON sessions (user_id, absolute_expires_at) WHERE revoked_at IS NULL;
CREATE INDEX idx_sessions_expiry ON sessions (absolute_expires_at) WHERE revoked_at IS NULL;

CREATE TABLE challenges (
    id              TEXT PRIMARY KEY,
    token_digest    BLOB NOT NULL UNIQUE CHECK (length(token_digest) = 32),
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    purpose         TEXT NOT NULL CHECK (purpose IN ('mfa_verify', 'password_change')),
    mfa_completed   INTEGER NOT NULL DEFAULT 0 CHECK (mfa_completed IN (0, 1)),
    auth_version    INTEGER NOT NULL CHECK (auth_version >= 1),
    csrf_nonce      BLOB NOT NULL CHECK (length(csrf_nonce) = 32),
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    consumed_at     TEXT NULL,
    revoked_at      TEXT NULL,
    CHECK (expires_at >= created_at),
    CHECK (NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL))
) STRICT;

CREATE INDEX idx_challenges_user_open ON challenges (user_id, expires_at)
    WHERE consumed_at IS NULL AND revoked_at IS NULL;

CREATE TABLE totp_factors (
    id              TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    encrypted_seed  BLOB NOT NULL CHECK (length(encrypted_seed) >= 16),
    nonce           BLOB NOT NULL CHECK (length(nonce) = 12),
    key_version     INTEGER NOT NULL CHECK (key_version >= 1),
    digits          INTEGER NOT NULL DEFAULT 6 CHECK (digits = 6),
    period_seconds  INTEGER NOT NULL DEFAULT 30 CHECK (period_seconds = 30),
    algorithm       TEXT NOT NULL DEFAULT 'SHA1' CHECK (algorithm = 'SHA1'),
    status          TEXT NOT NULL CHECK (status IN ('pending', 'active', 'disabled')),
    created_at      TEXT NOT NULL,
    confirmed_at    TEXT NULL,
    disabled_at     TEXT NULL,
    last_used_step  INTEGER NULL CHECK (last_used_step IS NULL OR last_used_step >= 0),
    CHECK (
        (status = 'pending'  AND confirmed_at IS NULL     AND disabled_at IS NULL) OR
        (status = 'active'   AND confirmed_at IS NOT NULL AND disabled_at IS NULL) OR
        (status = 'disabled' AND disabled_at IS NOT NULL)
    )
) STRICT;

CREATE UNIQUE INDEX uq_totp_active_per_user  ON totp_factors (user_id) WHERE status = 'active';
CREATE UNIQUE INDEX uq_totp_pending_per_user ON totp_factors (user_id) WHERE status = 'pending';

CREATE TABLE recovery_codes (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    batch_id    TEXT NOT NULL,
    code_prefix TEXT NOT NULL CHECK (length(code_prefix) = 4),
    code_hash   TEXT NOT NULL CHECK (length(code_hash) >= 16),
    created_at  TEXT NOT NULL,
    used_at     TEXT NULL,
    revoked_at  TEXT NULL,
    CHECK (NOT (used_at IS NOT NULL AND revoked_at IS NOT NULL))
) STRICT;

CREATE UNIQUE INDEX uq_recovery_user_batch_prefix ON recovery_codes (user_id, batch_id, code_prefix);
CREATE INDEX idx_recovery_user_usable ON recovery_codes (user_id, code_prefix)
    WHERE used_at IS NULL AND revoked_at IS NULL;

CREATE TABLE objects (
    id            TEXT PRIMARY KEY,
    byte_count    INTEGER NOT NULL CHECK (byte_count >= 0),
    sha256        TEXT NULL CHECK (sha256 IS NULL OR (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*')),
    detected_mime TEXT NULL,
    state         TEXT NOT NULL CHECK (state IN ('staging', 'quarantined', 'ready', 'purging', 'purged', 'missing', 'aborted')),
    created_at    TEXT NOT NULL,
    verified_at   TEXT NULL,
    purged_at     TEXT NULL,
    CHECK (state != 'ready'  OR (sha256 IS NOT NULL AND verified_at IS NOT NULL)),
    CHECK (state != 'purged' OR purged_at IS NOT NULL)
) STRICT;

CREATE INDEX idx_objects_state ON objects (state);

CREATE TABLE nodes (
    id          TEXT PRIMARY KEY,
    parent_id   TEXT NULL REFERENCES nodes(id) ON DELETE RESTRICT,
    kind        TEXT NOT NULL CHECK (kind IN ('folder', 'file')),
    name        TEXT NOT NULL,
    name_key    TEXT NOT NULL,
    creator_id  TEXT NULL REFERENCES users(id) ON DELETE RESTRICT,
    object_id   TEXT NULL UNIQUE REFERENCES objects(id) ON DELETE RESTRICT,
    state       TEXT NOT NULL CHECK (state IN ('pending', 'active', 'trashed', 'purging')),
    revision    INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    depth       INTEGER NOT NULL CHECK (depth >= 0 AND depth <= 64),
    created_at  TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    trashed_at  TEXT NULL,
    trashed_by  TEXT NULL REFERENCES users(id) ON DELETE RESTRICT,
    CHECK (parent_id IS NULL OR parent_id != id),
    CHECK (
        (parent_id IS NULL AND kind = 'folder' AND state = 'active' AND depth = 0
         AND name = '' AND name_key = '' AND creator_id IS NULL AND object_id IS NULL
         AND trashed_at IS NULL AND trashed_by IS NULL)
        OR
        (parent_id IS NOT NULL AND depth >= 1
         AND length(name) BETWEEN 1 AND 255 AND length(name_key) >= 1
         AND creator_id IS NOT NULL)
    ),
    CHECK (
        (kind = 'folder' AND object_id IS NULL AND state != 'pending')
        OR
        (kind = 'file' AND object_id IS NOT NULL)
    ),
    CHECK (
        (state = 'trashed' AND trashed_at IS NOT NULL AND trashed_by IS NOT NULL) OR
        (state = 'purging' AND trashed_at IS NOT NULL) OR
        (state IN ('pending', 'active') AND trashed_at IS NULL AND trashed_by IS NULL)
    )
) STRICT;

CREATE UNIQUE INDEX uq_nodes_single_root ON nodes ((1)) WHERE parent_id IS NULL;
CREATE UNIQUE INDEX uq_nodes_parent_name_live ON nodes (parent_id, name_key)
    WHERE parent_id IS NOT NULL AND state IN ('pending', 'active');
CREATE INDEX idx_nodes_parent_state ON nodes (parent_id, state);
CREATE INDEX idx_nodes_trashed ON nodes (trashed_at DESC) WHERE state = 'trashed';
CREATE INDEX idx_nodes_modified_active ON nodes (modified_at DESC) WHERE state = 'active';
CREATE INDEX idx_nodes_creator_state ON nodes (creator_id, state);

CREATE TABLE grants (
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    folder_id  TEXT NOT NULL REFERENCES nodes(id) ON DELETE RESTRICT,
    mask       INTEGER NOT NULL CHECK (mask IN (0, 1, 2, 3)),
    entry_type TEXT NOT NULL CHECK (entry_type IN ('personal', 'shared', 'override')),
    changed_by TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    changed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, folder_id),
    CHECK ((mask = 0 AND entry_type = 'override') OR (mask IN (1, 2, 3)))
) STRICT;

CREATE INDEX idx_grants_folder ON grants (folder_id);
CREATE INDEX idx_grants_user_entry ON grants (user_id, entry_type) WHERE mask > 0;

CREATE TABLE uploads (
    id                TEXT PRIMARY KEY,
    owner_id          TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    parent_id         TEXT NOT NULL REFERENCES nodes(id) ON DELETE RESTRICT,
    node_id           TEXT NULL UNIQUE REFERENCES nodes(id) ON DELETE RESTRICT,
    object_id         TEXT NOT NULL UNIQUE REFERENCES objects(id) ON DELETE RESTRICT,
    reserved_name     TEXT NOT NULL CHECK (length(reserved_name) BETWEEN 1 AND 255),
    reserved_name_key TEXT NOT NULL CHECK (length(reserved_name_key) >= 1),
    blind_submission  INTEGER NOT NULL DEFAULT 0 CHECK (blind_submission IN (0, 1)),
    declared_size     INTEGER NOT NULL CHECK (declared_size >= 0),
    chunk_size        INTEGER NOT NULL CHECK (chunk_size > 0),
    durable_offset    INTEGER NOT NULL DEFAULT 0 CHECK (durable_offset >= 0 AND durable_offset <= declared_size),
    client_sha256     TEXT NULL CHECK (client_sha256 IS NULL OR (length(client_sha256) = 64 AND client_sha256 NOT GLOB '*[^0-9a-f]*')),
    computed_sha256   TEXT NULL CHECK (computed_sha256 IS NULL OR (length(computed_sha256) = 64 AND computed_sha256 NOT GLOB '*[^0-9a-f]*')),
    declared_mime     TEXT NULL,
    status            TEXT NOT NULL CHECK (status IN (
        'initiated', 'uploading', 'completing', 'scanning', 'publishing',
        'completed', 'failed', 'quarantined', 'cancelled', 'expired', 'needs_review'
    )),
    failure_code      TEXT NULL,
    idempotency_key   TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 128),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    expires_at        TEXT NOT NULL,
    completed_at      TEXT NULL,
    CHECK (expires_at >= created_at),
    CHECK (
        (status IN ('initiated', 'uploading', 'completing', 'scanning', 'publishing', 'completed') AND node_id IS NOT NULL)
        OR
        (status IN ('failed', 'quarantined', 'cancelled', 'expired', 'needs_review'))
    ),
    CHECK (status != 'completed' OR (completed_at IS NOT NULL AND durable_offset = declared_size AND computed_sha256 IS NOT NULL))
) STRICT;

CREATE UNIQUE INDEX uq_uploads_owner_idempotency ON uploads (owner_id, idempotency_key);
CREATE INDEX idx_uploads_status_expires ON uploads (status, expires_at);
CREATE INDEX idx_uploads_owner_status ON uploads (owner_id, status);

CREATE TABLE upload_parts (
    upload_id   TEXT NOT NULL REFERENCES uploads(id) ON DELETE RESTRICT,
    offset      INTEGER NOT NULL CHECK (offset >= 0),
    byte_length INTEGER NOT NULL CHECK (byte_length > 0),
    sha256      TEXT NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    received_at TEXT NOT NULL,
    PRIMARY KEY (upload_id, offset)
) STRICT;

CREATE TABLE operations (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('publish_upload', 'purge_node', 'purge_object', 'cleanup_upload')),
    target_id       TEXT NOT NULL,
    phase           TEXT NOT NULL CHECK (phase IN ('prepared', 'executing', 'completed', 'failed', 'needs_review', 'aborted')),
    expected_sha256 TEXT NULL CHECK (expected_sha256 IS NULL OR (length(expected_sha256) = 64 AND expected_sha256 NOT GLOB '*[^0-9a-f]*')),
    expected_bytes  INTEGER NULL CHECK (expected_bytes IS NULL OR expected_bytes >= 0),
    retries         INTEGER NOT NULL DEFAULT 0 CHECK (retries >= 0),
    last_error_code TEXT NULL,
    payload_json    TEXT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    completed_at    TEXT NULL,
    CHECK (phase != 'completed' OR completed_at IS NOT NULL)
) STRICT;

CREATE INDEX idx_operations_open ON operations (phase, kind, updated_at)
    WHERE phase IN ('prepared', 'executing', 'needs_review');

CREATE TABLE events (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    id           TEXT NOT NULL UNIQUE,
    actor_id     TEXT NULL REFERENCES users(id) ON DELETE RESTRICT,
    target_type  TEXT NULL CHECK (target_type IS NULL OR target_type IN (
        'user', 'session', 'node', 'object', 'grant', 'upload', 'backup', 'job', 'system'
    )),
    target_id    TEXT NULL,
    action       TEXT NOT NULL CHECK (length(action) BETWEEN 3 AND 64),
    result       TEXT NOT NULL CHECK (result IN ('success', 'denied', 'failure', 'error')),
    bytes        INTEGER NULL CHECK (bytes IS NULL OR bytes >= 0),
    occurred_at  TEXT NOT NULL,
    request_id   TEXT NULL,
    context_json TEXT NULL
) STRICT;

CREATE INDEX idx_events_occurred ON events (occurred_at DESC, seq DESC);
CREATE INDEX idx_events_actor ON events (actor_id, occurred_at DESC);
CREATE INDEX idx_events_action ON events (action, occurred_at DESC);

CREATE TABLE jobs (
    run_id          TEXT PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN (
        'upload_finalize', 'upload_expire', 'purge_subtree',
        'reconcile_startup', 'integrity_verify', 'backup_run', 'wal_checkpoint'
    )),
    target_id       TEXT NULL,
    status          TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'needs_review', 'cancelled')),
    heartbeat_at    TEXT NULL,
    started_at      TEXT NULL,
    finished_at     TEXT NULL,
    last_success_at TEXT NULL,
    attempt         INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    error_code      TEXT NULL,
    error_detail    TEXT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
) STRICT;

CREATE INDEX idx_jobs_kind_status ON jobs (kind, status, updated_at DESC);

CREATE TABLE backup_runs (
    run_id              TEXT PRIMARY KEY,
    job_run_id          TEXT NULL REFERENCES jobs(run_id) ON DELETE RESTRICT,
    retention_tier      TEXT NOT NULL CHECK (retention_tier IN ('daily', 'weekly', 'pre_migration', 'manual')),
    status              TEXT NOT NULL CHECK (status IN ('running', 'verifying', 'verified', 'failed')),
    snapshot_id         TEXT NOT NULL UNIQUE,
    backup_volume_guid  TEXT NOT NULL,
    object_count        INTEGER NULL CHECK (object_count IS NULL OR object_count >= 0),
    total_bytes         INTEGER NULL CHECK (total_bytes IS NULL OR total_bytes >= 0),
    sqlite_integrity_ok INTEGER NULL CHECK (sqlite_integrity_ok IN (0, 1)),
    sqlite_fk_ok        INTEGER NULL CHECK (sqlite_fk_ok IN (0, 1)),
    manifest_verified   INTEGER NULL CHECK (manifest_verified IN (0, 1)),
    key_versions_json   TEXT NULL,
    started_at          TEXT NOT NULL,
    completed_at        TEXT NULL,
    error_code          TEXT NULL,
    error_detail        TEXT NULL,
    CHECK (
        status != 'verified'
        OR (sqlite_integrity_ok = 1 AND sqlite_fk_ok = 1 AND manifest_verified = 1 AND completed_at IS NOT NULL)
    )
) STRICT;

CREATE INDEX idx_backup_runs_status ON backup_runs (status, completed_at DESC);

CREATE TABLE store_metadata (
    id                             INTEGER PRIMARY KEY CHECK (id = 1),
    store_uuid                     TEXT NOT NULL,
    volume_guid                    TEXT NOT NULL,
    initialized_at                 TEXT NOT NULL,
    last_reconciled_at             TEXT NULL,
    purge_blocked_by_backup_run_id TEXT NULL REFERENCES backup_runs(run_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE auth_rate_limits (
    scope             TEXT NOT NULL CHECK (scope IN ('login_account', 'login_ip', 'mfa_user', 'mfa_ip', 'reauth_user')),
    bucket_key        TEXT NOT NULL CHECK (length(bucket_key) BETWEEN 1 AND 380),
    failure_count     INTEGER NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
    window_started_at TEXT NOT NULL,
    locked_until      TEXT NULL,
    updated_at        TEXT NOT NULL,
    PRIMARY KEY (scope, bucket_key)
) STRICT;

-- ============================================================================
-- Engine-Enforced Invariant Triggers
-- ============================================================================

-- 1. Never hard-delete users (preserve stable audit & file ownership references)
CREATE TRIGGER trg_users_prevent_delete
BEFORE DELETE ON users
BEGIN
    SELECT RAISE(ABORT, 'users rows must be soft-retired, never hard-deleted');
END;

-- 2. Prevent demoting, disabling, or retiring the last active admin (race-safe under WAL)
CREATE TRIGGER trg_users_protect_last_active_admin
BEFORE UPDATE ON users
WHEN OLD.role = 'admin' AND OLD.active = 1 AND OLD.deleted_at IS NULL
 AND NOT (NEW.role = 'admin' AND NEW.active = 1 AND NEW.deleted_at IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'cannot disable, demote, or delete the last active admin')
    WHERE (
        SELECT COUNT(*) FROM users
        WHERE role = 'admin' AND active = 1 AND deleted_at IS NULL AND id != OLD.id
    ) = 0;
END;

-- 3. Immutable synthetic root protection
CREATE TRIGGER trg_nodes_protect_root_update
BEFORE UPDATE ON nodes
WHEN OLD.parent_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'root node is immutable')
    WHERE NEW.parent_id IS NOT NULL
       OR NEW.kind != 'folder'
       OR NEW.name != ''
       OR NEW.name_key != ''
       OR NEW.state != 'active'
       OR NEW.depth != 0;
END;

CREATE TRIGGER trg_nodes_protect_root_delete
BEFORE DELETE ON nodes
WHEN OLD.parent_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'root node cannot be deleted');
END;

-- 4. Parent must be a folder and depth must equal parent.depth + 1
CREATE TRIGGER trg_nodes_validate_parent_insert
BEFORE INSERT ON nodes
WHEN NEW.parent_id IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'parent must be a folder with matching depth')
    WHERE NOT EXISTS (
        SELECT 1 FROM nodes p
        WHERE p.id = NEW.parent_id
          AND p.kind = 'folder'
          AND p.depth + 1 = NEW.depth
    );
END;

CREATE TRIGGER trg_nodes_validate_parent_update
BEFORE UPDATE OF parent_id, depth ON nodes
WHEN NEW.parent_id IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'parent must be a folder with matching depth')
    WHERE NOT EXISTS (
        SELECT 1 FROM nodes p
        WHERE p.id = NEW.parent_id
          AND p.kind = 'folder'
          AND p.depth + 1 = NEW.depth
    );
END;

-- 5. Never hard-delete active or trashed nodes directly (must transition through purging or be pending cleanup)
CREATE TRIGGER trg_nodes_prevent_live_delete
BEFORE DELETE ON nodes
WHEN OLD.state IN ('active', 'trashed')
BEGIN
    SELECT RAISE(ABORT, 'only pending or purging nodes may be hard-deleted');
END;

-- 6. Grants may only target non-root folders
CREATE TRIGGER trg_grants_folder_only_insert
BEFORE INSERT ON grants
BEGIN
    SELECT RAISE(ABORT, 'grants must target a non-root folder')
    WHERE NOT EXISTS (
        SELECT 1 FROM nodes n
        WHERE n.id = NEW.folder_id
          AND n.kind = 'folder'
          AND n.parent_id IS NOT NULL
    );
END;

CREATE TRIGGER trg_grants_folder_only_update
BEFORE UPDATE OF folder_id ON grants
BEGIN
    SELECT RAISE(ABORT, 'grants must target a non-root folder')
    WHERE NOT EXISTS (
        SELECT 1 FROM nodes n
        WHERE n.id = NEW.folder_id
          AND n.kind = 'folder'
          AND n.parent_id IS NOT NULL
    );
END;

-- 7. Audit events are strictly append-only
CREATE TRIGGER trg_events_no_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END;

CREATE TRIGGER trg_events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'audit events are append-only');
END;
```

---

## 4. State Transition Diagrams

### 4.1 Node Lifecycle (`nodes.state`)

```mermaid
stateDiagram-v2
    [*] --> pending : POST /uploads (file reservation, invisible)
    [*] --> active : POST /folders (atomic folder creation)
    pending --> active : Publish commit (atomic rename + final ACL check)
    pending --> [*] : Upload cancelled / expired / failed / quarantined (row deleted, name freed)
    active --> trashed : DELETE /nodes/{id} (sets trashed_at, trashed_by; bytes kept)
    trashed --> active : POST /trash/{id}/restore (ACL + ancestor + name check)
    trashed --> purging : DELETE /trash/{id} (admin + fresh auth + purge not backup-blocked)
    purging --> [*] : Purge job completes object unlink + deletes node row
```

### 4.2 Upload & Object Lifecycle (`uploads.status` & `objects.state`)

```mermaid
stateDiagram-v2
    [*] --> initiated : POST /uploads (object=staging, node=pending)
    initiated --> uploading : First PUT /parts/0 fsynced
    initiated --> completing : POST /complete on 0-byte file
    uploading --> uploading : Sequential PUT /parts/{offset}
    uploading --> completing : POST /complete (durable_offset == declared_size)
    completing --> scanning : Length + SHA-256 verified
    scanning --> publishing : Scanner clean -> operations.phase=prepared
    publishing --> completed : No-clobber rename + final DB commit (object=ready, node=active)
    initiated --> cancelled : DELETE /uploads/{id} or user retired
    uploading --> cancelled : DELETE /uploads/{id} or user retired
    initiated --> expired : TTL expiry job
    uploading --> expired : TTL expiry job
    completing --> failed : Size or SHA-256 mismatch
    scanning --> quarantined : Malware detected / scanner timeout / error (fail closed)
    publishing --> needs_review : Crash recovery detects revoked grant or ambiguous state
    needs_review --> completed : Admin resolves & approves (if object verified)
    needs_review --> failed : Admin rejects & aborts
```

---

## 5. Key Queries & Resolution of Stage 3 Edge Cases

### 5.1 Windows-Safe Name Validation (`app/storage/names.py`)
Applied to all folder creations, upload reservations, and renames **before** writing `name` / `name_key`:
1. Normalize Unicode to **NFC** (`unicodedata.normalize("NFC", raw)`).
2. Reject empty string, length > 255 UTF-8 chars (and reserve 9 chars headroom when blind suffix is needed so final name <= 255).
3. Reject path separators (`/`, `\`), NUL (`\x00`), ASCII control chars (`\x01`–`\x1F`, `\x7F`), bidi override characters (`U+202A`–`U+202E`, `U+2066`–`U+2069`), colon (`:` — blocks Windows Alternate Data Streams & drive prefixes), and Windows forbidden chars (`< > : " / \ | ? *`).
4. Reject trailing spaces or trailing dots (`.`, `..`, `foo. `, `foo.`).
5. Reject Windows reserved device names (case-insensitive stem before first `.`): `CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, and superscript variants `COM¹²³`, `LPT¹²³`.
6. Compute `name_key = name.casefold()`. Enforce uniqueness via `uq_nodes_parent_name_live` on `(parent_id, name_key) WHERE state IN ('pending', 'active')`.

### 5.2 Resolution of All Six Required Edge Cases

| Edge Case | Database & Transactional Resolution |
|---|---|
| **1. Blind folder creation (`W`-only)** | When effective mask on `parent_id` is `2` (`W`), server appends `-{8 lowercase hex}` CSPRNG suffix before normalizing `name_key` and retries up to 5× internally on rare random collision. Returns opaque UUIDv4 `id` handle + assigned name without sibling counts, revisions, or `409` conflict probes. |
| **2. Nested denial & subtree reopen** | Bounded recursive CTE walks ancestors from `target_folder` to root (`depth <= 64`). Nearest explicit row in `grants` for `user_id` determines grant mask; `effective_mask = user.capability_mask & grant.mask`. An explicit `mask = 0` (`entry_type = 'override'`) blocks inheritance. A deeper explicit grant (`mask IN (1,2,3)`, `entry_type IN ('shared','personal')`) reopens that deeper subtree as a separate entry point in `GET /roots`, while breadcrumbs stop at the first unreadable ancestor. |
| **3. Name collisions** | `uq_nodes_parent_name_live` covers `state IN ('pending', 'active')`. For `RW`/admin callers, collision against active OR pending sibling returns `409 name_conflict` (never auto-overwrite, never reveal whether colliding sibling is pending vs active). Trashed siblings do NOT block new creations; restoring a trashed sibling re-checks `uq_nodes_parent_name_live` and returns `409 name_conflict` unless caller supplies a non-colliding `new_name`. |
| **4. Pending uploads** | Modeled as `nodes.state = 'pending'`. Excluded from ALL listings, counts, search, recent files, downloads, previews, and trash queries. Cancelling, expiring, failing, or quarantining an upload deletes the `pending` node row and sets `uploads.node_id = NULL` inside one transaction, freeing `(parent_id, name_key)` while keeping the `uploads` row and `events` log intact. |
| **5. Ancestor trash hiding descendants** | Trashing marks ONLY the target subtree root (`state = 'trashed'`, `trashed_at`, `trashed_by`). Descendants keep their existing `state` (preserving already-trashed sub-items and all nested `grants` rows). Ancestor CTE checks that EVERY ancestor (and the node itself) has `state = 'active'`; thus any trashed ancestor immediately hides all descendants even if a user holds a direct deeper grant. On restore, admin sees preserved nested grants for review. |
| **6. Deleted users** | `trg_users_prevent_delete` blocks hard deletion. Retirement runs in `BEGIN IMMEDIATE`: (a) `trg_users_protect_last_active_admin` blocks retiring the last active admin; (b) sets `active = 0`, `role = 'user'`, `capability_mask = 0`, `password_hash = '!deleted'`, `deleted_at = now`, `auth_version = auth_version + 1`, `email_key = 'deleted:' || id || ':' || email_key`; (c) revokes sessions & challenges, disables TOTP & revokes recovery codes, deletes all `grants` rows for that user, cancels in-flight uploads; (d) retains all committed `nodes`, `objects`, and `events` intact under admin control. |

### 5.3 Canonical Effective-Permission Recursive CTE (Reference Query)
```sql
WITH RECURSIVE ancestors(id, parent_id, state, depth, hop) AS (
    SELECT n.id, n.parent_id, n.state, n.depth, 0
    FROM nodes n
    WHERE n.id = :target_folder_id AND n.kind = 'folder'
    UNION ALL
    SELECT p.id, p.parent_id, p.state, p.depth, a.hop + 1
    FROM nodes p
    JOIN ancestors a ON p.id = a.parent_id
    WHERE a.hop < 64
),
chain_health AS (
    SELECT
        COUNT(*) AS chain_len,
        SUM(CASE WHEN state != 'active' THEN 1 ELSE 0 END) AS inactive_count
    FROM ancestors
),
nearest_grant AS (
    SELECT g.mask, g.folder_id, a.hop
    FROM ancestors a
    JOIN grants g ON g.folder_id = a.id AND g.user_id = :user_id
    ORDER BY a.hop ASC
    LIMIT 1
)
SELECT
    ch.chain_len,
    ch.inactive_count,
    ng.folder_id AS grant_root_id,
    ng.hop AS grant_hop,
    CASE
        WHEN ch.chain_len = 0 OR ch.inactive_count > 0 THEN 0
        WHEN ng.mask IS NULL THEN 0
        ELSE (:user_capability_mask & ng.mask)
    END AS effective_mask
FROM chain_health ch
LEFT JOIN nearest_grant ng ON 1 = 1;
```

### 5.4 Protected-Subtree Check Before Non-Admin Rename / Trash
Before a non-admin (`RW`) renames or trashes folder `:folder_id`:
1. Reject (`403 grant_root_protected`) if `:folder_id` has ANY row in `grants` (for the caller or any other user).
2. Walk descendants of `:folder_id` (`hop <= 64`) and reject (`403 protected_subtree`, generic detail) if ANY strict descendant:
   - has ANY row in `grants` (for any user — catches both `mask = 0` denials and separately shared subtrees), OR
   - has `state = 'pending'` (in-flight upload inside subtree), OR
   - has `state = 'purging'`.

---

## 6. Migration & Rollback Strategy (Alembic)

1. **No automatic destructive migrations on boot**: App startup verifies Alembic `head` matches DB revision and **fails closed** on mismatch rather than auto-migrating live production data.
2. **Offline upgrade runbook**:
   - Stop `cloudflared` and CrownCloud Windows service.
   - Run verified `pre_migration` backup (`backup_runs.retention_tier = 'pre_migration'`).
   - Run `alembic upgrade head` against local NTFS DB.
   - Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`.
   - Start service and verify `/heartbeat` + startup reconciliation.
3. **Batch mode & rollback**:
   - Use Alembic `render_as_batch=True` for any SQLite `ALTER TABLE` operations.
   - Every migration provides a deterministic `downgrade()` tested in CI on a disposable DB copy (`upgrade base -> head -> seed -> downgrade -1 -> upgrade head`).
   - For any non-reversible data migration or production rollback, **restore the verified `pre_migration` SQLite backup** rather than running destructive `downgrade` against live production data.
   - Baseline migration `0001_initial_schema` `downgrade()` drops all triggers and tables in strict reverse dependency order (`auth_rate_limits`, `store_metadata`, `backup_runs`, `jobs`, `events`, `operations`, `upload_parts`, `uploads`, `grants`, `nodes`, `objects`, `recovery_codes`, `totp_factors`, `challenges`, `sessions`, `users`) and verifies zero residual user objects. Because `nodes.parent_id` is a self-referencing `ON DELETE RESTRICT` foreign key, a populated `0001` full-schema teardown in SQLite must disable `PRAGMA foreign_keys = OFF` outside the DDL transaction before `DROP TABLE nodes`, then immediately restore `PRAGMA foreign_keys = ON` and verify `PRAGMA integrity_check`.
