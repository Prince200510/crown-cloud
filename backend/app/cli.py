"""Local interactive CLI for offline store initialization, first-admin bootstrap, verification, and backups."""

from __future__ import annotations

import argparse
import getpass
import sys
import uuid
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig

from app.config import KeyRing, Settings
from app.db.engine import (
    assert_sqlite_version,
    build_sqlite_url,
    create_db_engine,
    make_session_factory,
    provision_wal_database,
    verify_db_startup,
    write_transaction,
)
from app.db.models import User, utc_now_iso
from app.db.repositories import count_users, ensure_store_initialized_rows
from app.security.passwords import hash_password_sync, normalize_email, validate_new_password
from app.services.audit import close_rotating_logger, configure_rotating_logger, record_audit_event
from app.services.backups import run_verified_backup
from app.storage.reconciliation import reconcile_on_startup
from app.storage.volume import check_volume_health, get_windows_volume_info, write_sentinel_files


def _alembic_config(db_path: Path) -> AlembicConfig:
    backend_root = Path(__file__).resolve().parents[1]
    ini_path = backend_root / "alembic.ini"
    cfg = AlembicConfig(str(ini_path))
    cfg.set_main_option("script_location", str(backend_root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", build_sqlite_url(db_path))
    return cfg


def cmd_init_store(settings: Settings) -> int:
    """Explicit offline store initialization: directories, key ring, WAL SQLite, migrations, root & sentinels."""
    assert_sqlite_version()
    if settings.db_path.exists() and settings.sentinel_path.exists():
        print("Error: Store is already initialized. Refusing to overwrite existing store.", file=sys.stderr)
        return 1

    for d in (
        settings.cc_storage_root,
        settings.state_dir,
        settings.staging_dir,
        settings.quarantine_dir,
        settings.objects_dir,
        settings.cc_log_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)

    if not settings.cc_key_file.exists():
        KeyRing.generate_file(settings.cc_key_file)
        print(f"Generated versioned key ring at {settings.cc_key_file}")

    vol_guid, fs_name = get_windows_volume_info(settings.cc_storage_root)
    if sys.platform == "win32" and fs_name and fs_name.upper() != "NTFS":
        print(f"Error: Storage root filesystem is {fs_name}; local NTFS is required.", file=sys.stderr)
        return 1
    if settings.cc_volume_guid and vol_guid and settings.cc_volume_guid.lower() != vol_guid.lower():
        print("Error: Storage root volume GUID does not match CC_VOLUME_GUID.", file=sys.stderr)
        return 1

    provision_wal_database(settings.db_path)
    alembic_command.upgrade(_alembic_config(settings.db_path), "head")

    store_uuid = str(uuid.uuid4())
    effective_guid = settings.cc_volume_guid or vol_guid or "local-dev-volume"
    engine = create_db_engine(settings.db_path)
    logger = configure_rotating_logger(settings.cc_log_dir)
    try:
        sf = make_session_factory(engine)
        with write_transaction(sf) as db:
            ensure_store_initialized_rows(db, store_uuid=store_uuid, volume_guid=effective_guid)
            record_audit_event(
                db,
                action="system.init_store",
                result="success",
                target_type="system",
                context={"store_uuid": store_uuid},
                logger=logger,
            )
        write_sentinel_files(settings, store_uuid=store_uuid, volume_guid=effective_guid)
        info = verify_db_startup(engine)
    finally:
        engine.dispose()
        close_rotating_logger(logger)

    print(
        f"CrownCloud store initialized successfully (SQLite {info['sqlite_version']}, "
        f"WAL={info['journal_mode']}, store_uuid={store_uuid})."
    )
    return 0


def cmd_bootstrap_admin(settings: Settings, *, email_arg: str | None = None) -> int:
    """Create the first administrator interactively with hidden password prompts against an empty user table."""
    assert_sqlite_version()
    if not settings.db_path.is_file():
        print("Error: Database does not exist. Run 'crowncloud-cli init-store' first.", file=sys.stderr)
        return 1

    engine = create_db_engine(settings.db_path)
    try:
        info = verify_db_startup(engine)
        health = check_volume_health(settings, info["store_uuid"])
        if not health.state_ok:
            print(f"Error: Store health check failed ({health.reason}).", file=sys.stderr)
            return 1

        sf = make_session_factory(engine)
        with write_transaction(sf) as db:
            if count_users(db) > 0:
                print(
                    "Error: Account table is not empty. bootstrap-admin only runs against an empty initialized DB.",
                    file=sys.stderr,
                )
                return 1

        raw_email = email_arg if email_arg is not None else input("Admin email: ").strip()
        try:
            display_email, email_key = normalize_email(raw_email)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        pw1 = getpass.getpass("Admin password (hidden): ")
        pw2 = getpass.getpass("Confirm admin password (hidden): ")
        if pw1 != pw2:
            print("Error: Passwords do not match.", file=sys.stderr)
            return 1

        pw_errors = validate_new_password(pw1, email=display_email)
        if pw_errors:
            for err in pw_errors:
                print(f"Error: {err}", file=sys.stderr)
            return 1

        pw_hash = hash_password_sync(pw1)
        now = utc_now_iso()
        admin_id = str(uuid.uuid4())
        logger = configure_rotating_logger(settings.cc_log_dir)
        try:
            with write_transaction(sf) as db:
                if count_users(db) > 0:
                    print("Error: Account table became non-empty concurrently.", file=sys.stderr)
                    return 1
                db.add(
                    User(
                        id=admin_id,
                        email=display_email,
                        email_key=email_key,
                        password_hash=pw_hash,
                        role="admin",
                        capability_mask=3,
                        quota_bytes=None,
                        active=1,
                        must_change=0,
                        auth_version=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                record_audit_event(
                    db,
                    action="admin.bootstrap",
                    result="success",
                    actor_id=admin_id,
                    target_type="user",
                    target_id=admin_id,
                    logger=logger,
                )
        finally:
            close_rotating_logger(logger)
        print(f"Bootstrapped initial administrator {display_email} (id={admin_id}).")
        return 0
    finally:
        engine.dispose()


def cmd_check_store(settings: Settings) -> int:
    engine = create_db_engine(settings.db_path)
    try:
        info = verify_db_startup(engine)
        health = check_volume_health(settings, info["store_uuid"])
        sf = make_session_factory(engine)
        with write_transaction(sf) as db:
            users_cnt = count_users(db)
        print(
            f"SQLite={info['sqlite_version']} WAL={info['journal_mode']} "
            f"state_ok={health.state_ok} objects_ok={health.objects_ok} "
            f"fs={health.filesystem} users={users_cnt} reason={health.reason}"
        )
        return 0 if (health.state_ok and health.objects_ok) else 1
    finally:
        engine.dispose()


def cmd_reconcile(settings: Settings) -> int:
    engine = create_db_engine(settings.db_path)
    logger = configure_rotating_logger(settings.cc_log_dir)
    try:
        verify_db_startup(engine)
        sf = make_session_factory(engine)
        summary = reconcile_on_startup(sf, settings, logger=logger)
        print(f"Reconciliation completed: {summary}")
        return 0
    finally:
        engine.dispose()
        close_rotating_logger(logger)


def cmd_run_backup(settings: Settings, *, tier: str, allow_same_volume: bool) -> int:
    engine = create_db_engine(settings.db_path)
    logger = configure_rotating_logger(settings.cc_log_dir)
    try:
        verify_db_startup(engine)
        sf = make_session_factory(engine)
        res = run_verified_backup(
            sf,
            settings,
            retention_tier=tier,
            allow_same_volume_for_test=allow_same_volume,
            logger=logger,
        )
        print(
            f"Backup {res.snapshot_id} status={res.status} objects={res.object_count} "
            f"bytes={res.total_bytes} integrity={res.sqlite_integrity_ok} fk={res.sqlite_fk_ok} manifest={res.manifest_verified}"
        )
        return 0 if res.status == "verified" else 1
    finally:
        engine.dispose()
        close_rotating_logger(logger)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crowncloud-cli", description="CrownCloud local administration CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-store", help="Initialize empty NTFS store, key ring, WAL SQLite DB, and sentinels")
    p_boot = sub.add_parser("bootstrap-admin", help="Create the initial admin account with hidden password prompts")
    p_boot.add_argument("--email", default=None, help="Admin email (password is ALWAYS prompted hidden)")
    sub.add_parser("check-store", help="Verify SQLite >=3.51.3, WAL, volume sentinel, and storage health")
    sub.add_parser("reconcile", help="Run idempotent startup reconciliation")
    p_bak = sub.add_parser("run-backup", help="Run verified online SQLite + object backup")
    p_bak.add_argument("--tier", choices=["daily", "weekly", "pre_migration", "manual"], default="manual")
    p_bak.add_argument("--allow-same-volume-for-test", action="store_true")

    args = parser.parse_args(argv)
    settings = Settings()  # type: ignore[call-arg]

    if args.command == "init-store":
        return cmd_init_store(settings)
    if args.command == "bootstrap-admin":
        return cmd_bootstrap_admin(settings, email_arg=args.email)
    if args.command == "check-store":
        return cmd_check_store(settings)
    if args.command == "reconcile":
        return cmd_reconcile(settings)
    if args.command == "run-backup":
        return cmd_run_backup(settings, tier=args.tier, allow_same_volume=args.allow_same_volume_for_test)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
