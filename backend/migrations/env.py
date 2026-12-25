"""Alembic migration environment configured for local NTFS SQLite WAL with batch mode."""

from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, event

from app.db.engine import assert_sqlite_version, build_sqlite_url
from app.db.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if url and "placeholder_override_by_env" not in url:
        return url
    db_path = os.environ.get("CC_DB_PATH")
    if db_path:
        return build_sqlite_url(Path(db_path))
    storage_root = os.environ.get("CC_STORAGE_ROOT")
    if storage_root:
        return build_sqlite_url(Path(storage_root) / "state" / "crowncloud.db")
    raise RuntimeError("Set CC_DB_PATH or CC_STORAGE_ROOT (or pass sqlalchemy.url) before running Alembic.")


def run_migrations_offline() -> None:
    assert_sqlite_version()
    context.configure(
        url=_resolve_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    assert_sqlite_version()
    url = _resolve_url()
    connectable = create_engine(url, connect_args={"timeout": 5.0}, future=True)

    @event.listens_for(connectable, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA foreign_keys = ON;")
            cur.execute("PRAGMA busy_timeout = 5000;")
            cur.execute("PRAGMA synchronous = FULL;")
        finally:
            cur.close()

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
