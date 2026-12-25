"""Integration tests: real on-disk SQLite WAL + FK across separate connections, migrations, and triggers."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest
from alembic import command as alembic_command
from sqlalchemy import text

from app.cli import _alembic_config
from app.config import Settings
from app.db.engine import create_db_engine, verify_db_startup


def test_wal_and_foreign_keys_verified_on_separate_connections(store_settings: Settings) -> None:
    eng1 = create_db_engine(store_settings.db_path)
    eng2 = create_db_engine(store_settings.db_path)
    try:
        info1 = verify_db_startup(eng1)
        info2 = verify_db_startup(eng2)
        assert info1["journal_mode"] == "wal"
        assert info2["journal_mode"] == "wal"
        assert info1["store_uuid"] == info2["store_uuid"]

        # Open two independent connections simultaneously and confirm PRAGMAs on both
        with eng1.connect() as c1, eng2.connect() as c2:
            assert str(c1.execute(text("PRAGMA journal_mode;")).scalar_one()).lower() == "wal"
            assert str(c2.execute(text("PRAGMA journal_mode;")).scalar_one()).lower() == "wal"
            assert int(c1.execute(text("PRAGMA foreign_keys;")).scalar_one()) == 1
            assert int(c2.execute(text("PRAGMA foreign_keys;")).scalar_one()) == 1
            assert int(c1.execute(text("PRAGMA busy_timeout;")).scalar_one()) == 5000
            assert int(c2.execute(text("PRAGMA synchronous;")).scalar_one()) == 2  # FULL
            assert str(c1.execute(text("PRAGMA integrity_check;")).scalar_one()).lower() == "ok"
            assert c2.execute(text("PRAGMA foreign_key_check;")).fetchall() == []
    finally:
        eng1.dispose()
        eng2.dispose()


def test_alembic_upgrade_downgrade_and_reupgrade_on_disposable_copy(
    store_settings: Settings,
    tmp_path: Path,
) -> None:
    copy_db = tmp_path / "migration_rollback_copy.db"
    shutil.copy2(store_settings.db_path, copy_db)
    cfg = _alembic_config(copy_db)

    alembic_command.downgrade(cfg, "base")
    conn = sqlite3.connect(str(copy_db))
    try:
        residual = conn.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
        ).fetchall()
        assert residual == []
    finally:
        conn.close()

    alembic_command.upgrade(cfg, "head")
    conn = sqlite3.connect(str(copy_db))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        assert conn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"users", "sessions", "challenges", "totp_factors", "recovery_codes", "nodes", "objects", "grants", "uploads", "upload_parts", "operations", "events", "jobs", "backup_runs", "store_metadata", "auth_rate_limits"}.issubset(tables)
    finally:
        conn.close()


def test_audit_events_append_only_triggers(store_settings: Settings) -> None:
    conn = sqlite3.connect(str(store_settings.db_path))
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE events SET result='denied'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM events")
    finally:
        conn.close()
