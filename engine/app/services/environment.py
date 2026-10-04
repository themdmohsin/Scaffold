"""environment.py — Phase 5 (secure environment) deterministic service layer.

The three-layer model (kept strictly separate per the Phase 5 brief):

    Layer 1  METADATA    what variables exist          environment_variables
    Layer 2  PERMISSIONS who may retrieve what         environment_access
    Layer 3  VALUES      the actual secret bytes       scaffold_secrets (secret_store.py)

Everything in THIS module is deterministic plain SQL/Python (repo rule #3) over
layers 1-2; layer 3 is delegated entirely to services/secret_store.py, which is
the only module allowed to touch ciphertext.

Audit trail (Feature 8): access decisions are written to the existing `events`
table as new additive event types — `env_variable_defined`, `env_value_set`,
`env_access_granted`, `env_access_revoked`, `env_secret_requested`,
`env_secret_access_denied`, `env_secret_retrieved`, `env_secret_rotated`,
`env_variable_removed`. Payloads carry ids, names, and outcomes ONLY — the
Phase 5 hard rule "log that access happened, never the secret itself" is
enforced here: no code path can put a value into a payload because values
never pass through this module at all.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    EnvironmentAccess,
    EnvironmentGroup,
    EnvironmentGroupMember,
    EnvironmentRequest,
    EnvironmentVariable,
    Event,
    Project,
    User,
)
from app.services import secret_store

ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
MAX_ENV_KEY_LEN = 120
MAX_ENV_DESCRIPTION_LEN = 500

EVENT_VARIABLE_DEFINED = "env_variable_defined"
EVENT_VALUE_SET = "env_value_set"
EVENT_ACCESS_GRANTED = "env_access_granted"
EVENT_ACCESS_REVOKED = "env_access_revoked"
EVENT_SECRET_REQUESTED = "env_secret_requested"
EVENT_SECRET_DENIED = "env_secret_access_denied"
EVENT_SECRET_RETRIEVED = "env_secret_retrieved"
EVENT_SECRET_ROTATED = "env_secret_rotated"
EVENT_VARIABLE_REMOVED = "env_variable_removed"

# Prompt 5 (one-step onboarding & secure environment transfer) — additive
# event types. Every payload carries ids/names/outcomes ONLY: no code path in
# this module can place a secret value into a payload, because values never
# pass through this module at all (layer 3 is secret_store's alone).
EVENT_REQUEST_CREATED = "env_request_created"
EVENT_REQUEST_APPROVED = "env_request_approved"
EVENT_REQUEST_DENIED = "env_request_denied"
EVENT_GROUP_CREATED = "env_group_created"
EVENT_GROUP_DELETED = "env_group_deleted"
EVENT_GROUP_MEMBER_ADDED = "env_group_member_added"
EVENT_GROUP_MEMBER_REMOVED = "env_group_member_removed"
EVENT_KEY_ROTATED = "env_key_rotated"
EVENT_TEMPLATE_GENERATED = "env_template_generated"

# Grant subjects (Prompt 5 §5). Deterministic authorization precedence when a
# caller matches SEVERAL active grants for one variable: the MOST SPECIFIC
# subject wins (user > group > role > all). Retrieval needs only the boolean,
# but status/audit surfaces name the winning grant — so the order is fixed
# here and documented in docs/ONBOARDING.md rather than left to SQL whim.
SUBJECT_USER = "user"
SUBJECT_ROLE = "role"
SUBJECT_GROUP = "group"
SUBJECT_ALL = "all"
GRANT_SUBJECTS = (SUBJECT_USER, SUBJECT_ROLE, SUBJECT_GROUP, SUBJECT_ALL)
_PRECEDENCE = {SUBJECT_USER: 0, SUBJECT_GROUP: 1, SUBJECT_ROLE: 2, SUBJECT_ALL: 3}


class GrantSubjectInvalid(ValueError):
    """subject_type outside {user, role, group, all}, or a subject grant
    missing/holding its subject id."""


class EnvKeyInvalid(ValueError):
    """The variable name fails the shape rule (SCREAMING_SNAKE_CASE)."""


# ---------------------------------------------------------------------------
# Pure helpers (no DB, no clock reads — unit-testable without Postgres)
# ---------------------------------------------------------------------------

def validate_key(key: str) -> str:
    """SCREAMING_SNAKE_CASE only — an env var key is not free text (it lands in
    generated .env.example files and audit events)."""
    k = (key or "").strip()
    if not k or len(k) > MAX_ENV_KEY_LEN or not ENV_KEY_RE.fullmatch(k):
        raise EnvKeyInvalid(
            "key must be SCREAMING_SNAKE_CASE (letters, digits, underscores, "
            "starting with a letter)"
        )
    return k


def status_of(variable: dict, configured: bool) -> str:
    """Dashboard status word — exactly the four the Phase 5 brief lists.
    Pure function so the UI wording can never drift from the API."""
    if configured:
        return "configured"
    return "required_missing" if variable.get("required") else "optional_missing"


def display_status(status: str) -> str:
    """Human label for the status word (UI copy lives next to the logic)."""
    return {
        "configured": "Configured",
        "required_missing": "Required · Missing",
        "optional_missing": "Optional · Not configured",
    }[status]


def validate_subject(subject_type: str, subject_id: str | None) -> tuple[str, str | None]:
    """Validate a grant subject pair. Pure — unit-testable without Postgres.

    user  -> subject_id must be None (the roster user_id carries the target)
    role  -> subject_id is the project_members role name ('owner'|'admin'|'member')
    group -> subject_id is the environment_groups row id (uuid string)
    all   -> subject_id must be None
    """
    t = (subject_type or SUBJECT_USER).strip().lower()
    if t not in GRANT_SUBJECTS:
        raise GrantSubjectInvalid(
            f"subject_type must be one of {', '.join(GRANT_SUBJECTS)}"
        )
    sid = (subject_id or "").strip() or None
    if t in (SUBJECT_USER, SUBJECT_ALL) and sid is not None:
        raise GrantSubjectInvalid(f"subject_type={t} must not carry a subject_id")
    if t in (SUBJECT_ROLE, SUBJECT_GROUP) and not sid:
        raise GrantSubjectInvalid(f"subject_type={t} requires subject_id")
    if t == SUBJECT_ROLE and sid not in ("owner", "admin", "member"):
        raise GrantSubjectInvalid("role grant subject_id must be owner, admin or member")
    return t, sid


def grant_precedence(subject_type: str) -> int:
    """Lower wins. Documented order: user > group > role > all."""
    return _PRECEDENCE.get(subject_type, 99)


def _utc(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def grant_is_active(row: dict, now: datetime) -> bool:
    """A grant counts only while un-revoked and un-expired. Pure (the clock is
    a parameter) so the expiry matrix is unit-testable without Postgres."""
    if row.get("revoked_at") is not None:
        return False
    expires = row.get("expires_at")
    if expires is not None and _utc(expires) <= _utc(now):
        return False
    return True


def best_grant(rows: list[dict], now: datetime) -> dict | None:
    """The winning grant among a caller's matches, deterministically:
    active only -> most specific subject -> latest expiry (never-expiring
    counts as latest) -> newest created -> lowest id. Pure."""
    active = [r for r in rows if grant_is_active(r, now)]
    if not active:
        return None
    return _best_grant_sorted(active, now)


def _best_grant_sorted(active: list[dict], now: datetime) -> dict | None:
    """Deterministic winner: precedence, then latest expiry (None = never,
    wins over any timestamp), then newest created_at, then id."""
    def key(r: dict):
        exp = r.get("expires_at")
        created = r.get("created_at")
        return (
            grant_precedence(r.get("subject_type", SUBJECT_USER)),
            0 if exp is None else 1,
            0.0 if exp is None else _ts(exp),
            -_ts(created) if created is not None else 0.0,
            str(r.get("id") or ""),
        )

    return sorted(active, key=key)[0]


def _ts(dt: datetime) -> float:
    """Timestamp that tolerates naive vs aware datetimes (Postgres returns
    aware TIMESTAMPTZ; unit tests may pass naive values)."""
    if dt.tzinfo is None:
        return dt.timestamp()
    return dt.timestamp()


def template_lines(rows: list[dict]) -> str:
    """`.env.example` body: names with EMPTY values, never a value, ever.
    The description is available separately (the `description` metadata field
    is served by GET /environment and the template endpoint's header)."""
    return "\n".join(f"{r['key']}=" for r in rows)


def pull_file_body(project_name: str, rows: list[dict]) -> str:
    """Body of the generated `.env.scaffold` file for `scaffold env pull`.
    Values come from the AUTHORIZED retrieval — the file is written by the
    developer's local command, never rendered in any UI. Non-secret values and
    secrets live here side by side: the file itself is the controlled artifact
    (gitignored pattern, review-before-use workflow)."""
    lines = [
        f"# .env.scaffold — generated by Scaffold env pull for project '{project_name}'.",
        "# Review before use. NEVER commit this file (.env* is gitignored; verify your",
        "# repo's .gitignore covers it). Scaffold's canonical template lives in .env.example.",
        "",
    ]
    for r in rows:
        desc = (r.get("description") or "").strip()
        if desc:
            lines.append(f"# {desc}")
        lines.append(f"{r['key']}={r.get('value') or ''}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# DB-backed deterministic operations
# ---------------------------------------------------------------------------

def _event(db: Session, project_id: uuid.UUID, type_: str, payload: dict) -> None:
    db.add(Event(project_id=project_id, type=type_, payload=payload))


def get_project(db: Session, project_id: uuid.UUID) -> Project:
    project = db.get(Project, project_id)
    if not project:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="project not found")
    return project


def require_member(db: Session, project_id: uuid.UUID, user_id: uuid.UUID | None) -> User:
    """The requester must be an ACTIVE member of THIS project — the Phase 5
    membership check. Project isolation: a user id from another project (or a
    removed member) can never see this project's environment."""
    if user_id is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="user_id is required")
    user = db.get(User, user_id)
    if not user or user.project_id != project_id or user.membership_status == "removed":
        from fastapi import HTTPException

        raise HTTPException(
            status_code=403,
            detail="requester is not an active member of this project",
        )
    return user


def require_owner_if_set(project: Project, requesting_user_id: uuid.UUID | None) -> None:
    """Owner-gate for metadata/grant mutations — the exact placeholder trust
    model every other owner-gated route uses (see routes/team.py): compared
    server-side to projects.owner_user_id; open until an owner is claimed."""
    if project.owner_user_id is None:
        return
    if requesting_user_id is None or requesting_user_id != project.owner_user_id:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="only the project owner can perform this action")


def list_variables(db: Session, project_id: uuid.UUID) -> list[dict]:
    """Layer 1 + a computed configured flag (layer 3 touched ONLY as a boolean —
    never a value). Bounded output; safe for the dashboard."""
    rows = db.scalars(
        select(EnvironmentVariable)
        .where(EnvironmentVariable.project_id == project_id)
        .order_by(EnvironmentVariable.key.asc())
    ).all()
    return [
        {
            "id": str(v.id),
            "project_id": str(v.project_id),
            "key": v.key,
            "description": v.description,
            "required": v.required,
            "is_secret": v.is_secret,
            "created_by": str(v.created_by) if v.created_by else None,
            "created_at": v.created_at.isoformat(),
            "updated_at": v.updated_at.isoformat(),
            "configured": has_value(db, v.id),
        }
        for v in rows
    ]


def has_value(db: Session, environment_variable_id: uuid.UUID) -> bool:
    """Configured = a ciphertext row exists. This is the ONLY bit of layer 3
    that metadata consumers ever learn (a boolean, never bytes)."""
    from sqlalchemy import text

    row = db.execute(
        text(
            "SELECT 1 FROM scaffold_secrets.environment_secrets "
            "WHERE environment_variable_id = :id LIMIT 1"
        ),
        {"id": environment_variable_id},
    ).first()
    return row is not None


def define_variable(
    db: Session,
    project_id: uuid.UUID,
    key: str,
    description: str | None,
    required: bool,
    is_secret: bool,
    created_by: uuid.UUID | None,
    value: str | None = None,
) -> dict:
    """Create (or re-describe) a variable. With `value`, the initial value is
    stored through the secret store in the same transaction."""
    try:
        clean_key = validate_key(key)
    except EnvKeyInvalid as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = db.scalar(
        select(EnvironmentVariable).where(
            EnvironmentVariable.project_id == project_id, EnvironmentVariable.key == clean_key
        )
    )
    if existing:
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail=f"{clean_key} is already defined for this project")

    var = EnvironmentVariable(
        project_id=project_id,
        key=clean_key,
        description=(description or "").strip() or None,
        required=required,
        is_secret=is_secret,
        created_by=created_by,
    )
    db.add(var)
    db.flush()

    if value is not None:
        try:
            secret_store.set_value(db, var.id, value)
        except secret_store.SecretStoreUnavailable:
            db.rollback()
            from fastapi import HTTPException

            raise HTTPException(
                status_code=503,
                detail="secret store unavailable: pgcrypto keyring missing — secret values cannot be stored",
            ) from None

    _event(
        db,
        project_id,
        EVENT_VARIABLE_DEFINED,
        {"key": clean_key, "required": required, "is_secret": is_secret,
         "created_by": str(created_by) if created_by else None},
    )
    db.commit()
    return variable_out(db, var)


def variable_out(db: Session, var: EnvironmentVariable) -> dict:
    return {
        "id": str(var.id),
        "project_id": str(var.project_id),
        "key": var.key,
        "description": var.description,
        "required": var.required,
        "is_secret": var.is_secret,
        "created_by": str(var.created_by) if var.created_by else None,
        "created_at": var.created_at.isoformat(),
        "updated_at": var.updated_at.isoformat(),
        "configured": has_value(db, var.id),
    }


def get_variable(db: Session, project_id: uuid.UUID, variable_id: uuid.UUID) -> EnvironmentVariable:
    var = db.scalar(
        select(EnvironmentVariable).where(
            EnvironmentVariable.id == variable_id, EnvironmentVariable.project_id == project_id
        )
    )
    if not var:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="environment variable not found")
    return var


def update_variable(
    db: Session,
    project: Project,
    var: EnvironmentVariable,
    requesting_user_id: uuid.UUID | None,
    description: str | None = None,
    required: bool | None = None,
    is_secret: bool | None = None,
    value: str | None = None,
    value_changed: bool = False,
) -> dict:
    """PATCH metadata and/or the value (value-only PATCH == rotation). Owner-gated
    once an owner exists. Value changes flow through secret_store only; the
    audit event records that it happened, never the value."""
    require_owner_if_set(project, requesting_user_id)

    changed: dict = {}
    if description is not None:
        var.description = description.strip() or None
        changed["description"] = True
    if required is not None:
        var.required = required
        changed["required"] = required
    if is_secret is not None:
        var.is_secret = is_secret
        changed["is_secret"] = is_secret

    had_value = has_value(db, var.id)
    if value_changed:
        try:
            secret_store.set_value(db, var.id, value or "")
        except secret_store.SecretStoreUnavailable:
            db.rollback()
            from fastapi import HTTPException

            raise HTTPException(
                status_code=503,
                detail="secret store unavailable: pgcrypto keyring missing — secret values cannot be stored",
            ) from None
        var.updated_at = datetime.now(timezone.utc)
        _event(
            db,
            project.id,
            EVENT_SECRET_ROTATED if had_value else EVENT_VALUE_SET,
            {"key": var.key, "via": "patch"},
        )
    elif changed:
        var.updated_at = datetime.now(timezone.utc)
        _event(db, project.id, "env_variable_updated", {"key": var.key, **changed})
    db.commit()
    return variable_out(db, var)


def remove_variable(
    db: Session,
    project: Project,
    var: EnvironmentVariable,
    requesting_user_id: uuid.UUID | None,
) -> dict:
    """DELETE metadata + ciphertext (CASCADE handles the grant rows; the
    ciphertext row is removed through the secret store before the ORM delete)."""
    require_owner_if_set(project, requesting_user_id)
    secret_store.clear_value(db, var.id)
    db.delete(var)
    _event(db, project.id, EVENT_VARIABLE_REMOVED, {"key": var.key})
    db.commit()
    return {"removed": True, "id": str(var.id), "key": var.key}


# ---------------------------------------------------------------------------
# Layer 2 — grants (access control)
# ---------------------------------------------------------------------------

def grant_access(
    db: Session,
    project: Project,
    var: EnvironmentVariable,
    user_id: uuid.UUID,
    granted_by: uuid.UUID | None,
    expires_at: datetime | None = None,
) -> dict:
    """Allow ONE member/agent of THIS project to retrieve ONE variable. No
    blanket project-member access is ever implied (Phase 5 Feature 3).
    Idempotent: a re-grant clears a previous revocation and updates the
    expiry instead of failing on the unique constraint."""
    target = db.get(User, user_id)
    if not target or target.project_id != project.id:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="user_id is not a member of this project")

    row = db.scalar(
        select(EnvironmentAccess).where(
            EnvironmentAccess.environment_variable_id == var.id,
            EnvironmentAccess.user_id == user_id,
            EnvironmentAccess.subject_type == SUBJECT_USER,
        )
    )
    if row:
        row.revoked_at = None
        row.expires_at = expires_at
        row.granted_by = granted_by
    else:
        row = EnvironmentAccess(
            environment_variable_id=var.id,
            user_id=user_id,
            granted_by=granted_by,
            subject_type=SUBJECT_USER,
            expires_at=expires_at,
        )
        db.add(row)
    db.flush()
    _event(
        db,
        project.id,
        EVENT_ACCESS_GRANTED,
        {"key": var.key, "user_id": str(user_id), "granted_by": str(granted_by) if granted_by else None,
         "subject_type": SUBJECT_USER, "expires_at": expires_at.isoformat() if expires_at else None},
    )
    db.commit()
    return grant_out(row, var, target)


def grant_subject_access(
    db: Session,
    project: Project,
    var: EnvironmentVariable,
    subject_type: str,
    subject_id: str | None,
    granted_by: uuid.UUID | None,
    expires_at: datetime | None = None,
) -> dict:
    """Grant a variable to a ROLE, a GROUP, or ALL project members (Prompt 5
    §5). A subject grant never names a single user; recipients resolve at
    retrieval time against active membership + group membership. Idempotent
    on (variable, subject): re-granting refreshes expiry/revocation."""
    try:
        clean_type, clean_id = validate_subject(subject_type, subject_id)
    except GrantSubjectInvalid as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if clean_type == SUBJECT_GROUP:
        group = get_group(db, project.id, uuid.UUID(clean_id))
        clean_id = str(group.id)

    row = db.scalar(
        select(EnvironmentAccess).where(
            EnvironmentAccess.environment_variable_id == var.id,
            EnvironmentAccess.subject_type == clean_type,
            (
                EnvironmentAccess.subject_id.is_(None)
                if clean_id is None
                else EnvironmentAccess.subject_id == clean_id
            ),
        )
    )
    if row:
        row.revoked_at = None
        row.expires_at = expires_at
        row.granted_by = granted_by
    else:
        row = EnvironmentAccess(
            environment_variable_id=var.id,
            user_id=None,
            granted_by=granted_by,
            subject_type=clean_type,
            subject_id=clean_id,
            expires_at=expires_at,
        )
        db.add(row)
    db.flush()
    _event(
        db,
        project.id,
        EVENT_ACCESS_GRANTED,
        {"key": var.key, "subject_type": clean_type, "subject_id": clean_id,
         "granted_by": str(granted_by) if granted_by else None,
         "expires_at": expires_at.isoformat() if expires_at else None},
    )
    db.commit()
    return grant_out(row, var, None)


def revoke_access(
    db: Session,
    project: Project,
    grant: EnvironmentAccess,
    var: EnvironmentVariable,
    requesting_user_id: uuid.UUID | None,
) -> dict:
    """Revoke = mark revoked_at (the row stays for the audit trail). Future
    retrievals fail immediately; the durable record supports 'who HAD
    access'. Re-granting the same subject un-revokes (see grant_* above)."""
    require_owner_if_set(project, requesting_user_id)
    grant.revoked_at = datetime.now(timezone.utc)
    _event(
        db,
        project.id,
        EVENT_ACCESS_REVOKED,
        {"key": var.key, "user_id": str(grant.user_id) if grant.user_id else None,
         "subject_type": grant.subject_type, "subject_id": grant.subject_id},
    )
    db.commit()
    return {"revoked": True, "id": str(grant.id)}


def get_grant(db: Session, project_id: uuid.UUID, grant_id: uuid.UUID) -> tuple[EnvironmentAccess, EnvironmentVariable] | None:
    row = db.get(EnvironmentAccess, grant_id)
    if not row:
        return None
    var = db.get(EnvironmentVariable, row.environment_variable_id)
    if not var or var.project_id != project_id:
        return None
    return row, var


def grants_for_variable(db: Session, var: EnvironmentVariable) -> list[dict]:
    """Every grant row for one variable — legacy user grants AND Prompt 5
    subject grants. Metadata only: names/ids/expiry, never a value."""
    rows = db.scalars(
        select(EnvironmentAccess).where(EnvironmentAccess.environment_variable_id == var.id)
    ).all()
    user_ids = [r.user_id for r in rows if r.user_id]
    users = {
        u.id: u
        for u in db.scalars(
            select(User).where(User.id.in_(user_ids or [uuid.uuid4()]))
        ).all()
    }
    groups = {
        g.id: g
        for g in db.scalars(
            select(EnvironmentGroup).where(
                EnvironmentGroup.id.in_(
                    [uuid.UUID(r.subject_id) for r in rows
                     if r.subject_type == SUBJECT_GROUP and r.subject_id]
                    or [uuid.uuid4()]
                )
            )
        ).all()
    }
    out = []
    for r in rows:
        group = groups.get(uuid.UUID(r.subject_id)) if r.subject_type == SUBJECT_GROUP and r.subject_id else None
        out.append(
            {
                "id": str(r.id),
                "environment_variable_id": str(r.environment_variable_id),
                "key": var.key,
                "user_id": str(r.user_id) if r.user_id else None,
                "user_name": users.get(r.user_id).name if r.user_id and users.get(r.user_id) else None,
                "subject_type": r.subject_type,
                "subject_id": r.subject_id,
                "subject_label": (
                    group.name if group else (r.subject_id if r.subject_type == SUBJECT_ROLE else None)
                ),
                "granted_by": str(r.granted_by) if r.granted_by else None,
                "created_at": r.created_at.isoformat(),
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "revoked_at": r.revoked_at.isoformat() if r.revoked_at else None,
                "active": grant_is_active(
                    {"revoked_at": r.revoked_at, "expires_at": r.expires_at}, datetime.now(timezone.utc)
                ),
            }
        )
    return out


def grant_out(row: EnvironmentAccess, var: EnvironmentVariable, user: User | None) -> dict:
    return {
        "id": str(row.id),
        "environment_variable_id": str(row.environment_variable_id),
        "key": var.key,
        "user_id": str(row.user_id) if row.user_id else None,
        "user_name": user.name if user else None,
        "subject_type": row.subject_type,
        "subject_id": row.subject_id,
        "granted_by": str(row.granted_by) if row.granted_by else None,
        "created_at": row.created_at.isoformat(),
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
    }


# ---------------------------------------------------------------------------
# Layer 3 — the request flow (Feature 4) and authorized retrieval (Feature 5/10)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Grant resolution (Prompt 5 §5) — deterministic, documented precedence
# ---------------------------------------------------------------------------


def matching_grants(
    db: Session,
    var: EnvironmentVariable,
    user_id: uuid.UUID,
    role: str | None,
) -> list[dict]:
    """Every grant row for THIS variable that names THIS caller: explicit user
    grants, their groups' grants, their project role's grant, and all-member
    grants. Membership itself is checked upstream (the route's require_member
    / MCP gate) — this function assumes an active member and answers only the
    grant question. Seeing a variable's NAME never implies access (the grant
    check precedes any configured-status disclosure)."""
    rows = db.scalars(
        select(EnvironmentAccess).where(
            EnvironmentAccess.environment_variable_id == var.id
        )
    ).all()
    group_ids = {
        str(g)
        for g in db.scalars(
            select(EnvironmentGroupMember.group_id).where(
                EnvironmentGroupMember.user_id == user_id
            )
        ).all()
    }
    out = []
    for r in rows:
        if r.subject_type == SUBJECT_USER:
            if r.user_id == user_id:
                out.append(_grant_row_dict(r))
        elif r.subject_type == SUBJECT_ALL:
            out.append(_grant_row_dict(r))
        elif r.subject_type == SUBJECT_ROLE:
            if role and r.subject_id == role:
                out.append(_grant_row_dict(r))
        elif r.subject_type == SUBJECT_GROUP:
            if r.subject_id in group_ids:
                out.append(_grant_row_dict(r))
    return out


def _grant_row_dict(r: EnvironmentAccess) -> dict:
    return {
        "id": str(r.id),
        "subject_type": r.subject_type,
        "subject_id": r.subject_id,
        "user_id": str(r.user_id) if r.user_id else None,
        "expires_at": r.expires_at,
        "revoked_at": r.revoked_at,
        "created_at": r.created_at,
    }


def resolve_grant(
    db: Session,
    var: EnvironmentVariable,
    user_id: uuid.UUID,
    role: str | None,
) -> tuple[dict | None, str | None]:
    """(winning grant, denial reason). Deterministic precedence: user > group
    > role > all (docs/ONBOARDING.md §'Authorization precedence'). A denial
    reason distinguishes expired vs revoked vs never-granted — never a value."""
    rows = matching_grants(db, var, user_id, role)
    now = datetime.now(timezone.utc)
    winner = best_grant(rows, now)
    if winner is not None:
        return winner, None
    # Why denied? Expired beats revoked in the message only when nothing else
    # is active — the wording is safe metadata either way.
    for r in rows:
        if r.get("revoked_at") is not None:
            return None, "access grant revoked"
    for r in rows:
        if r.get("expires_at") is not None:
            return None, "access grant expired"
    return None, "no access grant"


def request_secret(
    db: Session,
    project: Project,
    var: EnvironmentVariable,
    user: User,
    role: str | None = None,
) -> dict:
    """Agent/developer request flow: membership is already checked by the
    caller (require_member); this checks the GRANT, audits the outcome, and —
    only when authorized — returns the decrypted value.

    The value NEVER lands in an event payload, a log line, or any list
    endpoint: the retrieval response is the one and only carrier.
    """
    grant, denial_reason = resolve_grant(db, var, user.id, role)

    _event(
        db,
        project.id,
        EVENT_SECRET_REQUESTED,
        {"key": var.key, "user_id": str(user.id), "user_name": user.name, "kind": user.kind},
    )
    if grant is None:
        _event(
            db,
            project.id,
            EVENT_SECRET_DENIED,
            {"key": var.key, "user_id": str(user.id), "reason": denial_reason or "no access grant",
             "grant_id": None},
        )
        db.commit()
        from fastapi import HTTPException

        raise HTTPException(
            status_code=403,
            detail=(denial_reason or "no access grant") + " — ask the project owner to grant access",
        )

    try:
        value = secret_store.get_value(db, var.id)
    except Exception as exc:  # broken keyring/extension must fail closed, loudly
        db.rollback()
        from fastapi import HTTPException

        raise HTTPException(
            status_code=503,
            detail="secret store unavailable: value could not be decrypted",
        ) from exc

    if value is None:
        db.commit()
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="variable is defined but not configured")

    _event(
        db,
        project.id,
        EVENT_SECRET_RETRIEVED,
        {"key": var.key, "user_id": str(user.id), "grant_id": grant.get("id"),
         "granted_via": grant.get("subject_type")},
    )
    db.commit()
    return {"key": var.key, "value": value}


def pull_environment(db: Session, project: Project, user: User, role: str | None = None) -> dict:
    """`scaffold env pull` core: every variable this member is AUTHORIZED for.
    No grant (or an expired/revoked one) -> the variable is omitted entirely
    (never an error, never a value) so the command's output is exactly the
    safe superset of the caller's entitlement."""
    rows = db.scalars(
        select(EnvironmentVariable)
        .where(EnvironmentVariable.project_id == project.id)
        .order_by(EnvironmentVariable.key.asc())
    ).all()
    out = []
    for var in rows:
        grant, _denial = resolve_grant(db, var, user.id, role)
        if grant is None:
            continue  # not authorized: omitted, never a value
        try:
            value = secret_store.get_value(db, var.id)
        except Exception:
            db.rollback()
            value = None
        out.append(
            {
                "key": var.key,
                "value": value,
                "description": var.description,
                "is_secret": var.is_secret,
                "granted_via": grant.get("subject_type"),
                "expires_at": grant["expires_at"].isoformat() if grant.get("expires_at") else None,
            }
        )
    granted = len(out)
    _event(
        db,
        project.id,
        EVENT_SECRET_RETRIEVED,
        {"key": "*", "user_id": str(user.id), "count": granted, "via": "env_pull"},
    )
    db.commit()
    from sqlalchemy import func

    total_count = db.scalar(
        select(func.count()).where(EnvironmentVariable.project_id == project.id)
    ) or 0
    return {
        "project_id": str(project.id),
        "project_name": project.name,
        "values": out,
        "granted_count": granted,
        "total_count": total_count,
    }


# ---------------------------------------------------------------------------
# Groups (Prompt 5 §5) — the additive group abstraction over the roster
# ---------------------------------------------------------------------------


def get_group(db: Session, project_id: uuid.UUID, group_id: uuid.UUID) -> EnvironmentGroup:
    group = db.scalar(
        select(EnvironmentGroup).where(
            EnvironmentGroup.id == group_id, EnvironmentGroup.project_id == project_id
        )
    )
    if not group:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="environment group not found")
    return group


def create_group(
    db: Session,
    project: Project,
    name: str,
    description: str | None,
    created_by: uuid.UUID | None,
) -> dict:
    clean = (name or "").strip()
    if not clean or len(clean) > 80:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="group name must be 1-80 characters")
    existing = db.scalar(
        select(EnvironmentGroup).where(
            EnvironmentGroup.project_id == project.id, EnvironmentGroup.name == clean
        )
    )
    if existing:
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail=f"group {clean!r} already exists on this project")
    group = EnvironmentGroup(
        project_id=project.id, name=clean, description=description, created_by=created_by
    )
    db.add(group)
    db.flush()
    _event(db, project.id, EVENT_GROUP_CREATED, {"group_id": str(group.id), "name": clean})
    db.commit()
    return group_out(group, db)


def group_out(group: EnvironmentGroup, db: Session) -> dict:
    members = db.scalars(
        select(EnvironmentGroupMember).where(EnvironmentGroupMember.group_id == group.id)
    ).all()
    users = {
        u.id: u
        for u in db.scalars(
            select(User).where(User.id.in_([m.user_id for m in members] or [uuid.uuid4()]))
        ).all()
    }
    return {
        "id": str(group.id),
        "project_id": str(group.project_id),
        "name": group.name,
        "description": group.description,
        "created_by": str(group.created_by) if group.created_by else None,
        "created_at": group.created_at.isoformat(),
        "members": [
            {
                "user_id": str(m.user_id),
                "user_name": users.get(m.user_id).name if users.get(m.user_id) else None,
                "added_at": m.added_at.isoformat(),
            }
            for m in members
        ],
    }


def add_group_member(
    db: Session,
    project: Project,
    group: EnvironmentGroup,
    user_id: uuid.UUID,
    added_by: uuid.UUID | None,
) -> dict:
    target = db.get(User, user_id)
    if not target or target.project_id != project.id:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="user_id is not a member of this project")
    existing = db.scalar(
        select(EnvironmentGroupMember).where(
            EnvironmentGroupMember.group_id == group.id,
            EnvironmentGroupMember.user_id == user_id,
        )
    )
    if not existing:
        db.add(EnvironmentGroupMember(group_id=group.id, user_id=user_id, added_by=added_by))
        db.flush()
        _event(
            db,
            project.id,
            EVENT_GROUP_MEMBER_ADDED,
            {"group_id": str(group.id), "name": group.name, "user_id": str(user_id)},
        )
        db.commit()
    return group_out(group, db)


def remove_group_member(
    db: Session, project: Project, group: EnvironmentGroup, user_id: uuid.UUID
) -> dict:
    row = db.scalar(
        select(EnvironmentGroupMember).where(
            EnvironmentGroupMember.group_id == group.id,
            EnvironmentGroupMember.user_id == user_id,
        )
    )
    if row:
        db.delete(row)
        _event(
            db,
            project.id,
            EVENT_GROUP_MEMBER_REMOVED,
            {"group_id": str(group.id), "name": group.name, "user_id": str(user_id)},
        )
        db.commit()
    return {"removed": True, "group_id": str(group.id), "user_id": str(user_id)}


def delete_group(db: Session, project: Project, group: EnvironmentGroup) -> dict:
    """Group grants reference the group id; deleting the group leaves those
    grant rows pointing at a dead id — resolve_grant finds no members, so
    access ends immediately (the safe direction). Grant rows are removed so
    the grant list stays truthful."""
    db.execute(
        EnvironmentAccess.__table__.delete().where(
            EnvironmentAccess.subject_type == SUBJECT_GROUP,
            EnvironmentAccess.subject_id == str(group.id),
        )
    )
    db.delete(group)
    _event(db, project.id, EVENT_GROUP_DELETED, {"group_id": str(group.id), "name": group.name})
    db.commit()
    return {"deleted": True, "id": str(group.id)}


# ---------------------------------------------------------------------------
# Access requests (Prompt 5 §5/§6) — the approve/deny queue. Carries names and
# outcomes only; a request can never contain a secret value.
# ---------------------------------------------------------------------------


def create_request(
    db: Session,
    project: Project,
    var: EnvironmentVariable,
    user: User,
    note: str | None = None,
) -> dict:
    """File an access request. Deterministic rules:
    - a member who ALREADY has an active grant needs no request (409),
    - one PENDING request per (variable, user) (409 on duplicate),
    - a previously denied/approved request may be re-filed (fresh row)."""
    grant, _ = resolve_grant(db, var, user.id, None)
    if grant is not None:
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail="you already have access to this variable")
    pending = db.scalar(
        select(EnvironmentRequest).where(
            EnvironmentRequest.environment_variable_id == var.id,
            EnvironmentRequest.user_id == user.id,
            EnvironmentRequest.status == "pending",
        )
    )
    if pending:
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail="an access request for this variable is already pending")
    row = EnvironmentRequest(
        project_id=project.id,
        environment_variable_id=var.id,
        user_id=user.id,
        note=(note or "").strip()[:500] or None,
    )
    db.add(row)
    db.flush()
    _event(
        db,
        project.id,
        EVENT_REQUEST_CREATED,
        {"request_id": str(row.id), "key": var.key, "user_id": str(user.id), "user_name": user.name},
    )
    db.commit()
    return request_out(row, var, user, None)


def request_out(
    row: EnvironmentRequest,
    var: EnvironmentVariable | None,
    user: User | None,
    decider: User | None,
) -> dict:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "environment_variable_id": str(row.environment_variable_id),
        "key": var.key if var else None,
        "user_id": str(row.user_id),
        "user_name": user.name if user else None,
        "status": row.status,
        "note": row.note,
        "requested_at": row.requested_at.isoformat(),
        "decided_by": str(row.decided_by) if row.decided_by else None,
        "decided_by_name": decider.name if decider else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
    }


def list_requests(db: Session, project_id: uuid.UUID, status: str | None = None) -> list[dict]:
    """The owner/admin queue (or a filtered view). Metadata only."""
    stmt = select(EnvironmentRequest).where(EnvironmentRequest.project_id == project_id)
    if status in ("pending", "approved", "denied", "revoked"):
        stmt = stmt.where(EnvironmentRequest.status == status)
    rows = db.scalars(stmt.order_by(EnvironmentRequest.requested_at.desc()).limit(200)).all()
    vars_ = {
        v.id: v
        for v in db.scalars(
            select(EnvironmentVariable).where(
                EnvironmentVariable.id.in_([r.environment_variable_id for r in rows] or [uuid.uuid4()])
            )
        ).all()
    }
    users = {
        u.id: u
        for u in db.scalars(
            select(User).where(User.id.in_([r.user_id for r in rows] or [uuid.uuid4()]))
        ).all()
    }
    deciders = {
        u.id: u
        for u in db.scalars(
            select(User).where(User.id.in_([r.decided_by for r in rows if r.decided_by] or [uuid.uuid4()]))
        ).all()
    }
    return [
        request_out(r, vars_.get(r.environment_variable_id), users.get(r.user_id), deciders.get(r.decided_by))
        for r in rows
    ]


def decide_request(
    db: Session,
    project: Project,
    row: EnvironmentRequest,
    decision: str,
    decider_user_id: uuid.UUID | None,
    grant_expires_at: datetime | None = None,
) -> dict:
    """Approve or deny a PENDING request. Approval creates the real grant
    (individual user, optionally with expiry). Deterministic + idempotent:
    only 'pending' rows can flip, so a double-click cannot double-grant."""
    if row.status != "pending":
        from fastapi import HTTPException

        raise HTTPException(status_code=409, detail=f"request is already {row.status}")
    if decision not in ("approved", "denied"):
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="decision must be 'approved' or 'denied'")

    var = db.get(EnvironmentVariable, row.environment_variable_id)
    row.status = decision
    row.decided_by = decider_user_id
    row.decided_at = datetime.now(timezone.utc)
    if decision == "approved" and var is not None:
        grant_access(db, project, var, row.user_id, decider_user_id, expires_at=grant_expires_at)
    _event(
        db,
        project.id,
        EVENT_REQUEST_APPROVED if decision == "approved" else EVENT_REQUEST_DENIED,
        {"request_id": str(row.id), "key": var.key if var else None, "user_id": str(row.user_id),
         "decided_by": str(decider_user_id) if decider_user_id else None,
         "expires_at": grant_expires_at.isoformat() if grant_expires_at else None},
    )
    db.commit()
    return request_out(row, var, db.get(User, row.user_id), db.get(User, decider_user_id) if decider_user_id else None)


# ---------------------------------------------------------------------------
# My-access (Prompt 5 §3: `scaffold env status`) — metadata about the CALLER's
# grants: names, expiry, which subject matched. Never a value.
# ---------------------------------------------------------------------------


def my_access(db: Session, project: Project, user: User, role: str | None) -> list[dict]:
    rows = db.scalars(
        select(EnvironmentVariable)
        .where(EnvironmentVariable.project_id == project.id)
        .order_by(EnvironmentVariable.key.asc())
    ).all()
    out = []
    pending_ids = set(
        db.scalars(
            select(EnvironmentRequest.environment_variable_id).where(
                EnvironmentRequest.user_id == user.id,
                EnvironmentRequest.status == "pending",
            )
        ).all()
    )
    for var in rows:
        grant, denial = resolve_grant(db, var, user.id, role)
        configured = has_value(db, var.id)
        # A user who can SEE the name learns only metadata: whether they hold
        # access, and its state. A non-granted user is told the variable's
        # existence only if they are a member (they are, to call this) — but
        # never its value and never its configured state? Configured state is
        # safe metadata (the dashboard already shows it to all members).
        out.append(
            {
                "key": var.key,
                "description": var.description,
                "required": var.required,
                "is_secret": var.is_secret,
                "configured": configured,
                "authorized": grant is not None,
                "reason": denial if grant is None else None,
                "granted_via": grant.get("subject_type") if grant else None,
                "grant_id": grant.get("id") if grant else None,
                "expires_at": grant["expires_at"].isoformat() if grant and grant.get("expires_at") else None,
                # Prompt 5 additive: a pending access request by THIS caller.
                "request_status": "pending" if (grant is None and var.id in pending_ids) else None,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Project key rotation (Prompt 5 §7) — wraps secret_store.rotate_project_key
# with the audit event. Key material and values never appear in the event.
# ---------------------------------------------------------------------------


def rotate_project_key(db: Session, project: Project, name: str | None, rotated_by: uuid.UUID | None) -> dict:
    try:
        result = secret_store.get_store().rotate_project_key(db, project.id, name)
    except secret_store.SecretStoreUnavailable as exc:
        db.rollback()
        from fastapi import HTTPException

        raise HTTPException(status_code=409 if "already exists" in str(exc) else 503, detail=str(exc)) from exc
    _event(
        db,
        project.id,
        EVENT_KEY_ROTATED,
        {"keyring_name": result["keyring_name"], "rows_reencrypted": result["rows_reencrypted"],
         "rotated_by": str(rotated_by) if rotated_by else None},
    )
    db.commit()
    return result


# ---------------------------------------------------------------------------
# Template generation (Feature 6) — deterministic, value-free
# ---------------------------------------------------------------------------

def build_template(db: Session, project_id: uuid.UUID) -> dict:
    """`.env.example` contents: names + EMPTY values + a comment header from
    the metadata descriptions. Secrets and non-secrets look identical here —
    by design; a template carries no information about secretness."""
    rows = db.scalars(
        select(EnvironmentVariable)
        .where(EnvironmentVariable.project_id == project_id)
        .order_by(EnvironmentVariable.key.asc())
    ).all()
    return {
        "project_id": str(project_id),
        "project_name": None,  # filled by the route (needs the project row)
        "filename": ".env.example",
        "variables": [{"key": r.key, "description": r.description} for r in rows],
        "content": template_lines(
            [{"key": r.key} for r in rows]
        ),
        "count": len(rows),
    }


def record_template_event(db: Session, project_id: uuid.UUID, user_id: uuid.UUID | None, count: int) -> None:
    """§6 'template generated where relevant' — the CLI's `env template` command
    calls this via GET /environment/template:generate-event. The payload counts
    variables; it never names one (the template itself is value-free anyway)."""
    _event(
        db,
        project_id,
        EVENT_TEMPLATE_GENERATED,
        {"count": count, "user_id": str(user_id) if user_id else None, "via": "cli"},
    )
    db.commit()


# ---------------------------------------------------------------------------
# Audit readers (Feature 8) — bounded, value-free by construction
# ---------------------------------------------------------------------------

AUDIT_EVENT_TYPES = (
    EVENT_VARIABLE_DEFINED,
    EVENT_VALUE_SET,
    EVENT_ACCESS_GRANTED,
    EVENT_ACCESS_REVOKED,
    EVENT_SECRET_REQUESTED,
    EVENT_SECRET_DENIED,
    EVENT_SECRET_RETRIEVED,
    EVENT_SECRET_ROTATED,
    EVENT_VARIABLE_REMOVED,
    "env_variable_updated",
    # Prompt 5 additions (§6 auditing).
    EVENT_REQUEST_CREATED,
    EVENT_REQUEST_APPROVED,
    EVENT_REQUEST_DENIED,
    EVENT_GROUP_CREATED,
    EVENT_GROUP_DELETED,
    EVENT_GROUP_MEMBER_ADDED,
    EVENT_GROUP_MEMBER_REMOVED,
    EVENT_KEY_ROTATED,
    EVENT_TEMPLATE_GENERATED,
)


def audit_log(db: Session, project_id: uuid.UUID, limit: int = 50) -> list[dict]:
    """Newest audit events first. Payloads are stored value-free (see the event
    writers above) — this is a plain read, nothing to scrub."""
    rows = db.scalars(
        select(Event)
        .where(
            Event.project_id == project_id,
            Event.type.in_(AUDIT_EVENT_TYPES),
        )
        .order_by(Event.created_at.desc())
        .limit(min(max(limit, 1), 200))
    ).all()
    return [
        {
            "id": str(e.id),
            "type": e.type,
            "payload": e.payload,
            "created_at": e.created_at.isoformat(),
        }
        for e in rows
    ]
