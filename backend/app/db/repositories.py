"""Core database repository helpers for store initialization, users, and cursor encoding."""

from __future__ import annotations

import base64
import json
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Node, StoreMetadata, TotpFactor, User, utc_now_iso


def encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> dict:
    padded = cursor + "=" * ((4 - len(cursor) % 4) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid cursor")
    return data


def ensure_store_initialized_rows(db: Session, *, store_uuid: str, volume_guid: str) -> tuple[StoreMetadata, Node]:
    """Create singleton store_metadata row and immutable synthetic root folder (idempotent check)."""
    now = utc_now_iso()
    existing_meta = db.execute(select(StoreMetadata).where(StoreMetadata.id == 1)).scalar_one_or_none()
    if existing_meta is not None:
        raise FileExistsError("Store metadata is already initialized.")

    meta = StoreMetadata(
        id=1,
        store_uuid=store_uuid,
        volume_guid=volume_guid,
        initialized_at=now,
    )
    root = Node(
        id=str(uuid.uuid4()),
        parent_id=None,
        kind="folder",
        name="",
        name_key="",
        creator_id=None,
        object_id=None,
        state="active",
        revision=1,
        depth=0,
        created_at=now,
        modified_at=now,
    )
    db.add(meta)
    db.add(root)
    return meta, root


def count_users(db: Session) -> int:
    return int(db.execute(select(func.count()).select_from(User)).scalar_one())


def user_has_active_totp(db: Session, user_id: str) -> bool:
    return (
        db.execute(
            select(TotpFactor.id).where(TotpFactor.user_id == user_id, TotpFactor.status == "active").limit(1)
        ).first()
        is not None
    )


def get_root_node(db: Session) -> Node:
    root = db.execute(select(Node).where(Node.parent_id.is_(None))).scalar_one_or_none()
    if root is None:
        raise RuntimeError("Root node missing; store is not initialized.")
    return root
