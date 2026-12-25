"""Append-only DB audit logging and secret-redacting rotating JSON file logs."""

from __future__ import annotations

import json
import logging
import re
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditEvent, utc_now_iso

REDACTED_KEYS = frozenset(
    {
        "password",
        "temporary_password",
        "current_password",
        "new_password",
        "password_hash",
        "token",
        "csrf_token",
        "cookie",
        "set-cookie",
        "authorization",
        "secret",
        "secret_base32",
        "otpauth_uri",
        "encrypted_seed",
        "aead_key_b64",
        "csrf_key_b64",
        "recovery_codes",
        "code",
        "totp_code",
    }
)

_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"']+")


def sanitize_value(value: Any) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in REDACTED_KEYS:
                out[str(k)] = "[REDACTED]"
            else:
                out[str(k)] = sanitize_value(v)
        return out
    if isinstance(value, list):
        return [sanitize_value(v) for v in value[:50]]
    if isinstance(value, str):
        redacted = _WINDOWS_PATH_RE.sub("[REDACTED_PATH]", value)
        return redacted[:512]
    return value


def configure_rotating_logger(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("crowncloud")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    log_file = log_dir / "crowncloud.jsonl"
    existing_paths = {
        getattr(h, "baseFilename", None)
        for h in logger.handlers
        if isinstance(h, RotatingFileHandler)
    }
    if str(log_file.resolve()) not in existing_paths:
        handler = RotatingFileHandler(
            filename=str(log_file),
            maxBytes=10 * 1024 * 1024,
            backupCount=10,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    return logger


def emit_structured_log(
    logger: logging.Logger | None,
    *,
    level: str,
    event: str,
    request_id: str | None = None,
    actor_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    if logger is None:
        return
    record = {
        "ts": utc_now_iso(),
        "level": level,
        "event": event,
        "request_id": request_id,
        "actor_id": actor_id,
        "details": sanitize_value(details or {}),
    }
    line = json.dumps(record, separators=(",", ":"))
    if level == "ERROR":
        logger.error(line)
    elif level == "WARNING":
        logger.warning(line)
    else:
        logger.info(line)


def close_rotating_logger(logger: logging.Logger | None) -> None:
    if logger is None:
        return
    for handler in list(logger.handlers):
        if isinstance(handler, RotatingFileHandler):
            logger.removeHandler(handler)
            handler.close()


def record_audit_event(
    db: Session,
    *,
    action: str,
    result: str,
    actor_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    bytes_count: int | None = None,
    request_id: str | None = None,
    context: dict[str, Any] | None = None,
    logger: logging.Logger | None = None,
) -> AuditEvent:
    """Insert an append-only audit row inside the caller's active SQLite transaction."""
    # Flush pending parent rows (e.g., newly created users) so actor_id FK always resolves
    db.flush()
    safe_ctx = sanitize_value(context) if context else None
    ev = AuditEvent(
        id=str(uuid.uuid4()),
        actor_id=actor_id,
        target_type=target_type,
        target_id=target_id,
        action=action,
        result=result,
        bytes=bytes_count,
        occurred_at=utc_now_iso(),
        request_id=request_id,
        context_json=json.dumps(safe_ctx, separators=(",", ":")) if safe_ctx else None,
    )
    db.add(ev)
    emit_structured_log(
        logger,
        level="INFO" if result == "success" else "WARNING",
        event=action,
        request_id=request_id,
        actor_id=actor_id,
        details={"result": result, "target_type": target_type, "target_id": target_id, "bytes": bytes_count, **(safe_ctx or {})},
    )
    return ev
