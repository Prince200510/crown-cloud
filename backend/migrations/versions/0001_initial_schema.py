"""0001 initial CrownCloud v1 STRICT schema, indexes, and invariant triggers.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-25
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS: list[str] = [
    """CREATE TABLE users (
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
    ) STRICT""",
    "CREATE INDEX idx_users_active_role ON users (role, active) WHERE deleted_at IS NULL",
    """CREATE TABLE sessions (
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
    ) STRICT""",
    "CREATE INDEX idx_sessions_user_live ON sessions (user_id, absolute_expires_at) WHERE revoked_at IS NULL",
    "CREATE INDEX idx_sessions_expiry ON sessions (absolute_expires_at) WHERE revoked_at IS NULL",
    """CREATE TABLE challenges (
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
    ) STRICT""",
    """CREATE INDEX idx_challenges_user_open ON challenges (user_id, expires_at)
       WHERE consumed_at IS NULL AND revoked_at IS NULL""",
    """CREATE TABLE totp_factors (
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
    ) STRICT""",
    "CREATE UNIQUE INDEX uq_totp_active_per_user  ON totp_factors (user_id) WHERE status = 'active'",
    "CREATE UNIQUE INDEX uq_totp_pending_per_user ON totp_factors (user_id) WHERE status = 'pending'",
    """CREATE TABLE recovery_codes (
        id          TEXT PRIMARY KEY,
        user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        batch_id    TEXT NOT NULL,
        code_prefix TEXT NOT NULL CHECK (length(code_prefix) = 4),
        code_hash   TEXT NOT NULL CHECK (length(code_hash) >= 16),
        created_at  TEXT NOT NULL,
        used_at     TEXT NULL,
        revoked_at  TEXT NULL,
        CHECK (NOT (used_at IS NOT NULL AND revoked_at IS NOT NULL))
    ) STRICT""",
    "CREATE UNIQUE INDEX uq_recovery_user_batch_prefix ON recovery_codes (user_id, batch_id, code_prefix)",
    """CREATE INDEX idx_recovery_user_usable ON recovery_codes (user_id, code_prefix)
       WHERE used_at IS NULL AND revoked_at IS NULL""",
    """CREATE TABLE objects (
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
    ) STRICT""",
    "CREATE INDEX idx_objects_state ON objects (state)",
    """CREATE TABLE nodes (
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
    ) STRICT""",
    "CREATE UNIQUE INDEX uq_nodes_single_root ON nodes ((1)) WHERE parent_id IS NULL",
    """CREATE UNIQUE INDEX uq_nodes_parent_name_live ON nodes (parent_id, name_key)
       WHERE parent_id IS NOT NULL AND state IN ('pending', 'active')""",
    "CREATE INDEX idx_nodes_parent_state ON nodes (parent_id, state)",
    "CREATE INDEX idx_nodes_trashed ON nodes (trashed_at DESC) WHERE state = 'trashed'",
    "CREATE INDEX idx_nodes_modified_active ON nodes (modified_at DESC) WHERE state = 'active'",
    "CREATE INDEX idx_nodes_creator_state ON nodes (creator_id, state)",
    """CREATE TABLE grants (
        user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        folder_id  TEXT NOT NULL REFERENCES nodes(id) ON DELETE RESTRICT,
        mask       INTEGER NOT NULL CHECK (mask IN (0, 1, 2, 3)),
        entry_type TEXT NOT NULL CHECK (entry_type IN ('personal', 'shared', 'override')),
        changed_by TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        changed_at TEXT NOT NULL,
        PRIMARY KEY (user_id, folder_id),
        CHECK ((mask = 0 AND entry_type = 'override') OR (mask IN (1, 2, 3)))
    ) STRICT""",
    "CREATE INDEX idx_grants_folder ON grants (folder_id)",
    "CREATE INDEX idx_grants_user_entry ON grants (user_id, entry_type) WHERE mask > 0",
    """CREATE TABLE uploads (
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
    ) STRICT""",
    "CREATE UNIQUE INDEX uq_uploads_owner_idempotency ON uploads (owner_id, idempotency_key)",
    "CREATE INDEX idx_uploads_status_expires ON uploads (status, expires_at)",
    "CREATE INDEX idx_uploads_owner_status ON uploads (owner_id, status)",
    """CREATE TABLE upload_parts (
        upload_id   TEXT NOT NULL REFERENCES uploads(id) ON DELETE RESTRICT,
        offset      INTEGER NOT NULL CHECK (offset >= 0),
        byte_length INTEGER NOT NULL CHECK (byte_length > 0),
        sha256      TEXT NOT NULL CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
        received_at TEXT NOT NULL,
        PRIMARY KEY (upload_id, offset)
    ) STRICT""",
    """CREATE TABLE operations (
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
    ) STRICT""",
    """CREATE INDEX idx_operations_open ON operations (phase, kind, updated_at)
       WHERE phase IN ('prepared', 'executing', 'needs_review')""",
    """CREATE TABLE events (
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
    ) STRICT""",
    "CREATE INDEX idx_events_occurred ON events (occurred_at DESC, seq DESC)",
    "CREATE INDEX idx_events_actor ON events (actor_id, occurred_at DESC)",
    "CREATE INDEX idx_events_action ON events (action, occurred_at DESC)",
    """CREATE TABLE jobs (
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
    ) STRICT""",
    "CREATE INDEX idx_jobs_kind_status ON jobs (kind, status, updated_at DESC)",
    """CREATE TABLE backup_runs (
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
    ) STRICT""",
    "CREATE INDEX idx_backup_runs_status ON backup_runs (status, completed_at DESC)",
    """CREATE TABLE store_metadata (
        id                             INTEGER PRIMARY KEY CHECK (id = 1),
        store_uuid                     TEXT NOT NULL,
        volume_guid                    TEXT NOT NULL,
        initialized_at                 TEXT NOT NULL,
        last_reconciled_at             TEXT NULL,
        purge_blocked_by_backup_run_id TEXT NULL REFERENCES backup_runs(run_id) ON DELETE RESTRICT
    ) STRICT""",
    """CREATE TABLE auth_rate_limits (
        scope             TEXT NOT NULL CHECK (scope IN ('login_account', 'login_ip', 'mfa_user', 'mfa_ip', 'reauth_user')),
        bucket_key        TEXT NOT NULL CHECK (length(bucket_key) BETWEEN 1 AND 380),
        failure_count     INTEGER NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
        window_started_at TEXT NOT NULL,
        locked_until      TEXT NULL,
        updated_at        TEXT NOT NULL,
        PRIMARY KEY (scope, bucket_key)
    ) STRICT""",
    # Triggers
    """CREATE TRIGGER trg_users_prevent_delete
       BEFORE DELETE ON users
       BEGIN
           SELECT RAISE(ABORT, 'users rows must be soft-retired, never hard-deleted');
       END""",
    """CREATE TRIGGER trg_users_protect_last_active_admin
       BEFORE UPDATE ON users
       WHEN OLD.role = 'admin' AND OLD.active = 1 AND OLD.deleted_at IS NULL
        AND NOT (NEW.role = 'admin' AND NEW.active = 1 AND NEW.deleted_at IS NULL)
       BEGIN
           SELECT RAISE(ABORT, 'cannot disable, demote, or delete the last active admin')
           WHERE (
               SELECT COUNT(*) FROM users
               WHERE role = 'admin' AND active = 1 AND deleted_at IS NULL AND id != OLD.id
           ) = 0;
       END""",
    """CREATE TRIGGER trg_nodes_protect_root_update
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
       END""",
    """CREATE TRIGGER trg_nodes_protect_root_delete
       BEFORE DELETE ON nodes
       WHEN OLD.parent_id IS NULL
       BEGIN
           SELECT RAISE(ABORT, 'root node cannot be deleted');
       END""",
    """CREATE TRIGGER trg_nodes_validate_parent_insert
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
       END""",
    """CREATE TRIGGER trg_nodes_validate_parent_update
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
       END""",
    """CREATE TRIGGER trg_nodes_prevent_live_delete
       BEFORE DELETE ON nodes
       WHEN OLD.state IN ('active', 'trashed')
       BEGIN
           SELECT RAISE(ABORT, 'only pending or purging nodes may be hard-deleted');
       END""",
    """CREATE TRIGGER trg_grants_folder_only_insert
       BEFORE INSERT ON grants
       BEGIN
           SELECT RAISE(ABORT, 'grants must target a non-root folder')
           WHERE NOT EXISTS (
               SELECT 1 FROM nodes n
               WHERE n.id = NEW.folder_id
                 AND n.kind = 'folder'
                 AND n.parent_id IS NOT NULL
           );
       END""",
    """CREATE TRIGGER trg_grants_folder_only_update
       BEFORE UPDATE OF folder_id ON grants
       BEGIN
           SELECT RAISE(ABORT, 'grants must target a non-root folder')
           WHERE NOT EXISTS (
               SELECT 1 FROM nodes n
               WHERE n.id = NEW.folder_id
                 AND n.kind = 'folder'
                 AND n.parent_id IS NOT NULL
           );
       END""",
    """CREATE TRIGGER trg_events_no_update
       BEFORE UPDATE ON events
       BEGIN
           SELECT RAISE(ABORT, 'audit events are append-only');
       END""",
    """CREATE TRIGGER trg_events_no_delete
       BEFORE DELETE ON events
       BEGIN
           SELECT RAISE(ABORT, 'audit events are append-only');
       END""",
]

TRIGGERS_TO_DROP: list[str] = [
    "trg_events_no_delete",
    "trg_events_no_update",
    "trg_grants_folder_only_update",
    "trg_grants_folder_only_insert",
    "trg_nodes_prevent_live_delete",
    "trg_nodes_validate_parent_update",
    "trg_nodes_validate_parent_insert",
    "trg_nodes_protect_root_delete",
    "trg_nodes_protect_root_update",
    "trg_users_protect_last_active_admin",
    "trg_users_prevent_delete",
]

TABLES_TO_DROP: list[str] = [
    "auth_rate_limits",
    "store_metadata",
    "backup_runs",
    "jobs",
    "events",
    "operations",
    "upload_parts",
    "uploads",
    "grants",
    "nodes",
    "objects",
    "recovery_codes",
    "totp_factors",
    "challenges",
    "sessions",
    "users",
]


def upgrade() -> None:
    for stmt in UPGRADE_STATEMENTS:
        op.execute(text(stmt))


def downgrade() -> None:
    # SQLite self-referencing FK on nodes(parent_id) requires disabling FK checks
    # outside the active transaction during full 0001 teardown, or deleting nodes bottom-up.
    # Deleting rows bottom-up inside the transaction works with PRAGMA foreign_keys = ON!
    for trg in TRIGGERS_TO_DROP:
        op.execute(text(f"DROP TRIGGER IF EXISTS {trg}"))
    # Clear self-referencing nodes bottom-up so DROP TABLE nodes succeeds cleanly under FK=ON
    op.execute(text("DELETE FROM auth_rate_limits"))
    op.execute(text("DELETE FROM store_metadata"))
    op.execute(text("DELETE FROM backup_runs"))
    op.execute(text("DELETE FROM jobs"))
    op.execute(text("DELETE FROM events"))
    op.execute(text("DELETE FROM operations"))
    op.execute(text("DELETE FROM upload_parts"))
    op.execute(text("DELETE FROM uploads"))
    op.execute(text("DELETE FROM grants"))
    # Delete nodes in descending depth order (children before parents)
    for depth in range(64, -1, -1):
        op.execute(text(f"DELETE FROM nodes WHERE depth = {depth}"))
    for tbl in TABLES_TO_DROP:
        op.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
