"""Centralized RBAC + nearest-ancestor folder ACL enforcement (matches docs/authorization-matrix.md)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import Grant, Node, User

MASK_NONE = 0
MASK_R = 1
MASK_W = 2
MASK_RW = 3

MASK_TO_STR = {0: "NONE", 1: "R", 2: "W", 3: "RW"}
STR_TO_MASK = {"NONE": 0, "R": 1, "W": 2, "RW": 3}

EFFECTIVE_FOLDER_CTE = text(
    """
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
    LEFT JOIN nearest_grant ng ON 1 = 1
    """
)


@dataclass(frozen=True, slots=True)
class AccessResolution:
    exists_active: bool
    effective_mask: int
    grant_root_id: str | None
    is_explicit_grant_root: bool

    @property
    def can_read(self) -> bool:
        return (self.effective_mask & MASK_R) != 0

    @property
    def can_write(self) -> bool:
        return (self.effective_mask & MASK_W) != 0

    @property
    def can_modify(self) -> bool:
        return self.effective_mask == MASK_RW

    @property
    def is_blind_write(self) -> bool:
        return self.effective_mask == MASK_W


def is_chain_active(db: Session, node_id: str) -> bool:
    row = db.execute(
        text(
            """
            WITH RECURSIVE anc(id, parent_id, state, hop) AS (
                SELECT id, parent_id, state, 0 FROM nodes WHERE id = :nid
                UNION ALL
                SELECT p.id, p.parent_id, p.state, a.hop + 1
                FROM nodes p JOIN anc a ON p.id = a.parent_id
                WHERE a.hop < 64
            )
            SELECT COUNT(*) AS cnt, SUM(CASE WHEN state != 'active' THEN 1 ELSE 0 END) AS bad
            FROM anc
            """
        ),
        {"nid": node_id},
    ).mappings().one()
    return int(row["cnt"] or 0) > 0 and int(row["bad"] or 0) == 0


def resolve_folder_access(db: Session, user: User, folder_id: str) -> AccessResolution:
    """Resolve effective permissions for `user` on folder `folder_id`."""
    folder = db.execute(
        select(Node).where(Node.id == folder_id, Node.kind == "folder")
    ).scalar_one_or_none()
    if folder is None:
        return AccessResolution(False, MASK_NONE, None, False)

    if user.role == "admin":
        active = is_chain_active(db, folder.id)
        return AccessResolution(active, MASK_RW if active else MASK_NONE, None, False)

    row = db.execute(
        EFFECTIVE_FOLDER_CTE,
        {
            "target_folder_id": folder.id,
            "user_id": user.id,
            "user_capability_mask": user.capability_mask,
        },
    ).mappings().one()
    chain_len = int(row["chain_len"] or 0)
    inactive = int(row["inactive_count"] or 0)
    eff = int(row["effective_mask"] or 0)
    grant_root_id = row["grant_root_id"]
    grant_hop = row["grant_hop"]
    return AccessResolution(
        exists_active=(chain_len > 0 and inactive == 0),
        effective_mask=eff,
        grant_root_id=grant_root_id,
        is_explicit_grant_root=(grant_root_id == folder.id and grant_hop == 0),
    )


def resolve_node_access(db: Session, user: User, node: Node) -> AccessResolution:
    """Resolve effective permissions on a folder or file (files derive from their containing folder)."""
    if node.state != "active":
        return AccessResolution(False, MASK_NONE, None, False)
    if node.kind == "folder":
        return resolve_folder_access(db, user, node.id)
    if node.parent_id is None:
        return AccessResolution(False, MASK_NONE, None, False)
    res = resolve_folder_access(db, user, node.parent_id)
    return AccessResolution(
        exists_active=res.exists_active,
        effective_mask=res.effective_mask,
        grant_root_id=res.grant_root_id,
        is_explicit_grant_root=False,
    )


def get_trimmed_breadcrumbs(db: Session, user: User, node: Node) -> list[dict[str, str]]:
    """Walk upward from node and stop before the first unreadable ancestor (or synthetic root)."""
    rows = db.execute(
        text(
            """
            WITH RECURSIVE anc(id, parent_id, name, kind, state, hop) AS (
                SELECT id, parent_id, name, kind, state, 0 FROM nodes WHERE id = :nid
                UNION ALL
                SELECT p.id, p.parent_id, p.name, p.kind, p.state, a.hop + 1
                FROM nodes p JOIN anc a ON p.id = a.parent_id
                WHERE a.hop < 64
            )
            SELECT id, parent_id, name, kind, state, hop
            FROM anc
            ORDER BY hop ASC
            """
        ),
        {"nid": node.id},
    ).mappings().all()

    crumbs: list[dict[str, str]] = []
    for item in rows:
        if item["parent_id"] is None:
            break  # Never include synthetic invisible root
        if item["state"] != "active":
            break
        if user.role != "admin":
            folder_id = item["id"] if item["kind"] == "folder" else item["parent_id"]
            if not folder_id:
                break
            acc = resolve_folder_access(db, user, folder_id)
            if not acc.can_read:
                break
        crumbs.append({"id": item["id"], "name": item["name"]})
    crumbs.reverse()
    return crumbs


def folder_has_any_grant(db: Session, folder_id: str) -> bool:
    return (
        db.execute(select(Grant.folder_id).where(Grant.folder_id == folder_id).limit(1)).first()
        is not None
    )


def folder_has_protected_descendants(db: Session, folder_id: str) -> bool:
    """Return True if any strict descendant of folder_id has an explicit grant (any user), pending upload, or purging state."""
    cnt = db.execute(
        text(
            """
            WITH RECURSIVE desc_nodes(id, state, hop) AS (
                SELECT id, state, 1 FROM nodes WHERE parent_id = :fid
                UNION ALL
                SELECT c.id, c.state, d.hop + 1
                FROM nodes c JOIN desc_nodes d ON c.parent_id = d.id
                WHERE d.hop < 64
            )
            SELECT COUNT(*) FROM desc_nodes dn
            WHERE dn.state IN ('pending', 'purging')
               OR EXISTS (SELECT 1 FROM grants g WHERE g.folder_id = dn.id)
            """
        ),
        {"fid": folder_id},
    ).scalar_one()
    return int(cnt) > 0


def folder_has_pending_or_purging_descendants(db: Session, folder_id: str) -> bool:
    cnt = db.execute(
        text(
            """
            WITH RECURSIVE desc_nodes(id, state, hop) AS (
                SELECT id, state, 1 FROM nodes WHERE parent_id = :fid
                UNION ALL
                SELECT c.id, c.state, d.hop + 1
                FROM nodes c JOIN desc_nodes d ON c.parent_id = d.id
                WHERE d.hop < 64
            )
            SELECT COUNT(*) FROM desc_nodes WHERE state IN ('pending', 'purging')
            """
        ),
        {"fid": folder_id},
    ).scalar_one()
    return int(cnt) > 0


def count_nested_grants_in_subtree(db: Session, folder_id: str) -> int:
    cnt = db.execute(
        text(
            """
            WITH RECURSIVE subtree(id, hop) AS (
                SELECT id, 0 FROM nodes WHERE id = :fid
                UNION ALL
                SELECT c.id, s.hop + 1
                FROM nodes c JOIN subtree s ON c.parent_id = s.id
                WHERE s.hop < 64
            )
            SELECT COUNT(*) FROM grants g JOIN subtree s ON s.id = g.folder_id
            """
        ),
        {"fid": folder_id},
    ).scalar_one()
    return int(cnt)


def list_user_roots(db: Session, user: User) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Return (personal_roots, shared_roots) hiding any root whose ancestor is inactive/trashed."""
    if user.role == "admin":
        root = db.execute(select(Node).where(Node.parent_id.is_(None))).scalar_one_or_none()
        if root is None:
            return [], []
        top_folders = (
            db.execute(
                select(Node)
                .where(Node.parent_id == root.id, Node.kind == "folder", Node.state == "active")
                .order_by(Node.name_key.asc())
            )
            .scalars()
            .all()
        )
        personal = [
            {"id": f.id, "name": f.name, "entry_type": "personal", "effective_mask": "RW"}
            for f in top_folders
        ]
        return personal, []

    rows = db.execute(
        select(Grant, Node)
        .join(Node, Node.id == Grant.folder_id)
        .where(
            Grant.user_id == user.id,
            Grant.mask > 0,
            Grant.entry_type.in_(("personal", "shared")),
            Node.kind == "folder",
            Node.state == "active",
        )
        .order_by(Node.name_key.asc())
    ).all()

    personal_list: list[dict[str, str]] = []
    shared_list: list[dict[str, str]] = []
    for grant, node in rows:
        eff = user.capability_mask & grant.mask
        if eff <= 0:
            continue
        if not is_chain_active(db, node.id):
            continue
        entry = {
            "id": node.id,
            "name": node.name,
            "entry_type": grant.entry_type,
            "effective_mask": MASK_TO_STR[eff],
        }
        if grant.entry_type == "personal":
            personal_list.append(entry)
        else:
            shared_list.append(entry)
    return personal_list, shared_list


def list_readable_folder_ids(db: Session, user: User) -> set[str]:
    """Compute exact set of active folder IDs where user has Read (`effective_mask & 1 != 0`)."""
    if user.role == "admin":
        rows = db.execute(
            text(
                """
                WITH RECURSIVE active_tree(id, hop) AS (
                    SELECT id, 0 FROM nodes WHERE parent_id IS NULL AND state = 'active'
                    UNION ALL
                    SELECT c.id, t.hop + 1
                    FROM nodes c JOIN active_tree t ON c.parent_id = t.id
                    WHERE c.kind = 'folder' AND c.state = 'active' AND t.hop < 64
                )
                SELECT id FROM active_tree
                """
            )
        ).scalars().all()
        return set(rows)

    if (user.capability_mask & MASK_R) == 0:
        return set()

    # Load all active folders and this user's grants, then propagate top-down respecting nearest override
    rows = db.execute(
        text(
            """
            WITH RECURSIVE active_tree(id, parent_id, depth, hop) AS (
                SELECT id, parent_id, depth, 0 FROM nodes WHERE parent_id IS NULL AND state = 'active'
                UNION ALL
                SELECT c.id, c.parent_id, c.depth, t.hop + 1
                FROM nodes c JOIN active_tree t ON c.parent_id = t.id
                WHERE c.kind = 'folder' AND c.state = 'active' AND t.hop < 64
            )
            SELECT id, parent_id, depth FROM active_tree ORDER BY depth ASC
            """
        )
    ).mappings().all()
    user_grants = {
        g.folder_id: g.mask
        for g in db.execute(select(Grant).where(Grant.user_id == user.id)).scalars().all()
    }
    inherited_mask: dict[str, int] = {}
    readable: set[str] = set()
    for r in rows:
        fid = r["id"]
        pid = r["parent_id"]
        if fid in user_grants:
            raw_mask = user_grants[fid]
        elif pid is not None and pid in inherited_mask:
            raw_mask = inherited_mask[pid]
        else:
            raw_mask = 0
        inherited_mask[fid] = raw_mask
        eff = user.capability_mask & raw_mask
        if (eff & MASK_R) != 0 and pid is not None:
            readable.add(fid)
    return readable


def can_access_trash_root(db: Session, user: User, node: Node) -> bool:
    """Verify if user may view/restore trashed subtree root `node`."""
    if node.state != "trashed" or node.parent_id is None:
        return False
    if user.role == "admin":
        return True
    if user.capability_mask != MASK_RW:
        return False
    # Parent and all its ancestors must be active with RW for this user
    parent_acc = resolve_folder_access(db, user, node.parent_id)
    if not parent_acc.exists_active or not parent_acc.can_modify:
        return False
    # Non-admin cannot see/restore trashed grant roots or folders with protected descendants
    if node.kind == "folder":
        if folder_has_any_grant(db, node.id) or folder_has_protected_descendants(db, node.id):
            return False
    return True
