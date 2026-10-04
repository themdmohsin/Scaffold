"""cli_auth.py — device-code handshake for `scaffold join` (Prompt 5 §1).

The CLI cannot open a Supabase login itself (no browser session, and the
standing rule forbids typing passwords into the CLI). Flow:

  1. CLI  -> POST /auth/cli/device-start   -> {device_code, user_code, verify_url}
     (the device_code stays on the machine; the user_code is what the human
      sees and the dashboard page displays back — they are different values)
  2. CLI  -> opens/prints the dashboard verify URL (browser sign-in happens
     there, against Supabase — no credential ever touches the CLI)
  3. CLI  -> polls GET  /auth/cli/device-poll?device_code=...
  4. Dashboard (signed-in JWT) -> POST /auth/cli/exchange {code: <device_code>}
     -> mints a scoped PAT and RETURNS IT to the dashboard page
  5. The dashboard page relays the PAT to the CLI's loopback listener
     (http://127.0.0.1:<port>/callback) — loopback only, same machine
  6. CLI stores the PAT in the OS keychain (credentials.py)

Storage: device codes are stored HASHED (SHA-256) with a 10-minute expiry and
single-use consumption — a leaked row is not a usable code. Poll responses
never reveal anything beyond pending/ready.

No LLM anywhere (repo rule #3). Deterministic by construction.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

DEVICE_CODE_TTL_SECONDS = 600  # 10 minutes to complete the browser hop
POLL_INTERVAL_SECONDS = 2

_SCHEMA_CREATION = """
CREATE TABLE IF NOT EXISTS scaffold_secrets.cli_device_codes (
  device_code_hash TEXT PRIMARY KEY,
  project_id       UUID,
  device_label     TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at       TIMESTAMPTZ NOT NULL,
  consumed_at      TIMESTAMPTZ
)
"""


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _ensure_schema(db: Session) -> None:
    db.execute(text(_SCHEMA_CREATION))


def start(db: Session, project_id: str | None, device_label: str | None) -> dict:
    """Create a pending device-code row; return the codes the CLI needs."""
    _ensure_schema(db)
    device_code = "scaffold-device-" + secrets.token_urlsafe(24)
    user_code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    db.execute(
        text(
            "INSERT INTO scaffold_secrets.cli_device_codes "
            "(device_code_hash, project_id, device_label, expires_at) "
            "VALUES (:h, :pid, :label, :exp)"
        ),
        {
            "h": _hash(device_code),
            "pid": project_id or None,
            "label": (device_label or "")[:80] or None,
            "exp": _expiry(),
        },
    )
    db.commit()
    return {
        "device_code": device_code,
        "user_code": user_code,
        "expires_in": DEVICE_CODE_TTL_SECONDS,
        "poll_interval": POLL_INTERVAL_SECONDS,
    }


def _expiry() -> datetime:
    return datetime.fromtimestamp(time.time() + DEVICE_CODE_TTL_SECONDS, tz=timezone.utc)


def status(db: Session, device_code: str) -> str:
    """'ready' (the dashboard posted the code), 'pending', or 'expired'."""
    _ensure_schema(db)
    row = db.execute(
        text(
            "SELECT consumed_at, expires_at FROM scaffold_secrets.cli_device_codes "
            "WHERE device_code_hash = :h"
        ),
        {"h": _hash((device_code or "").strip())},
    ).first()
    if row is None:
        return "expired"
    if row.consumed_at is not None:
        return "expired"  # consumed = used up; the PAT was already relayed
    if row.expires_at < datetime.now(timezone.utc):
        return "expired"
    return "pending"


def consume(db: Session, device_code: str) -> dict | None:
    """Approve-side lookup: mark the code consumed and return its metadata
    (project binding, device label). None when unknown/expired/already used.
    The caller commits after minting the PAT; on a non-human caller the
    route calls put_back() so the code is not burned."""
    _ensure_schema(db)
    h = _hash((device_code or "").strip())
    row = db.execute(
        text(
            "SELECT project_id, device_label, expires_at, consumed_at "
            "FROM scaffold_secrets.cli_device_codes WHERE device_code_hash = :h"
        ),
        {"h": h},
    ).first()
    if row is None or row.consumed_at is not None or row.expires_at < datetime.now(timezone.utc):
        return None
    db.execute(
        text("UPDATE scaffold_secrets.cli_device_codes SET consumed_at = now() WHERE device_code_hash = :h"),
        {"h": h},
    )
    db.commit()
    return {"project_id": row.project_id, "device_label": row.device_label}


def put_back(db: Session, device_code: str) -> None:
    """Undo a consume() (the approval leg failed after burning the code)."""
    db.execute(
        text(
            "UPDATE scaffold_secrets.cli_device_codes SET consumed_at = NULL "
            "WHERE device_code_hash = :h"
        ),
        {"h": _hash((device_code or "").strip())},
    )
    db.commit()
