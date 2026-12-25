"""SQLAlchemy 2 SQLite WAL engine, >=3.51.3 runtime enforcement, and serialized write transactions."""

from __future__ import annotations

import random
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

MIN_SQLITE_VERSION = (3, 51, 3)


def assert_sqlite_version() -> tuple[int, int, int]:
    """Fail closed if loaded Python sqlite3 lacks the 3.51.3 WAL-reset corruption fix."""
    ver = sqlite3.sqlite_version_info
    if ver < MIN_SQLITE_VERSION:
        raise RuntimeError(
            f"SQLite {sqlite3.sqlite_version} does not include the mandatory WAL-reset fix; "
            f"SQLite >= {'.'.join(map(str, MIN_SQLITE_VERSION))} is required."
        )
    return ver


def build_sqlite_url(db_path: Path) -> str:
    return f"sqlite:///{db_path.as_posix()}"


def create_db_engine(db_path: Path) -> Engine:
    assert_sqlite_version()
    engine = create_engine(
        build_sqlite_url(db_path),
        connect_args={
            "timeout": 5.0,
            "check_same_thread": False,
            "isolation_level": None,  # Explicit transaction control for BEGIN IMMEDIATE
        },
        pool_pre_ping=True,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: Any, _connection_record: Any) -> None:
        cursor = dbapi_conn.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON;")
            cursor.execute("PRAGMA busy_timeout = 5000;")
            cursor.execute("PRAGMA synchronous = FULL;")
            cursor.execute("PRAGMA temp_store = MEMORY;")
        finally:
            cursor.close()

    return engine


def provision_wal_database(db_path: Path) -> None:
    """Provision a new SQLite file with WAL mode, 4096 page size, and incremental auto_vacuum."""
    assert_sqlite_version()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA page_size = 4096;")
        conn.execute("PRAGMA auto_vacuum = INCREMENTAL;")
        mode = conn.execute("PRAGMA journal_mode = WAL;").fetchone()[0]
        if str(mode).lower() != "wal":
            raise RuntimeError(f"Failed to enable WAL mode; got {mode!r}")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA synchronous = FULL;")
        conn.commit()
    finally:
        conn.close()


def verify_db_startup(engine: Engine) -> dict[str, Any]:
    """Verify SQLite runtime >= 3.51.3, WAL active, foreign_keys ON, and store_metadata present."""
    assert_sqlite_version()
    with engine.connect() as conn:
        journal_mode = str(conn.execute(text("PRAGMA journal_mode;")).scalar_one()).lower()
        fk_enabled = int(conn.execute(text("PRAGMA foreign_keys;")).scalar_one())
        if journal_mode != "wal":
            raise RuntimeError(f"Expected SQLite WAL mode, found {journal_mode!r}")
        if fk_enabled != 1:
            raise RuntimeError("PRAGMA foreign_keys is not enabled")
        meta = conn.execute(
            text("SELECT store_uuid, volume_guid, initialized_at FROM store_metadata WHERE id = 1")
        ).mappings().first()
        if meta is None:
            raise RuntimeError("Store is not initialized (missing store_metadata row). Run init-store.")
        return {
            "sqlite_version": sqlite3.sqlite_version,
            "journal_mode": journal_mode,
            "store_uuid": meta["store_uuid"],
            "volume_guid": meta["volume_guid"],
        }


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@contextmanager
def read_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def write_transaction(
    session_factory: sessionmaker[Session],
    *,
    max_retries: int = 3,
) -> Iterator[Session]:
    """Execute a short serialized BEGIN IMMEDIATE write transaction with bounded SQLITE_BUSY retries."""
    attempt = 0
    while True:
        session = session_factory()
        try:
            session.execute(text("BEGIN IMMEDIATE"))
            yield session
            session.commit()
            return
        except OperationalError as exc:
            session.rollback()
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt < max_retries:
                attempt += 1
                time.sleep(random.uniform(0.05, 0.25) * attempt)
                continue
            raise
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
