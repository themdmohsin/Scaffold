"""secret_store.py — the ONLY module in the codebase that touches secret VALUES.

Repo rule honored: "never store plaintext secrets in ordinary PostgreSQL fields."
Values live ONLY in `scaffold_secrets.environment_secrets.encrypted`, wrapped
with pgcrypto's PGP symmetric encryption (AES-256) under a keyring row that
lives in the same database. Three hard properties:

1. ONE WRITER/READER. Every other module (routes, MCP tools, retrieval, the
   reason pipeline) reaches secret metadata through the ORM — but VALUES only
   through the SecretStore protocol below. A code search for
   "environment_secrets" finds this file and the migrations, nothing else.

2. THE PLAINTEXT NEVER PERSISTS OUTSIDE THE CIPHERTEXT COLUMN. Writes bind the
   value as a single-statement CTE: `pgp_sym_encrypt(..., 'cipher-algo=aes256')`
   runs server-side; the plaintext exists in the statement's bind parameters and
   in the ciphertext column, nowhere else. Reads decrypt server-side in the
   SELECT and return the value to the (authorized) caller's memory only.

3. THE WRAPPING KEY NEVER LEAVES THE DATABASE. The key material sits in
   `scaffold_secrets.keyring.key_id` and is resolved by a subquery INSIDE the
   same statement — the engine never selects the key into Python. Every
   ciphertext row records WHICH keyring row wrapped it (`key_id`), which is
   what makes lazy re-encryption (below) possible.

BACKEND ABSTRACTION (Prompt 5 §8). `get_store()` returns the configured
backend; `SCAFFOLD_SECRET_BACKEND` selects it (default `pgcrypto`):

    pgcrypto        the default — no external product required (dev + prod)
    supabase-vault  registered drop-in point; NOT configured here -> fail closed
    external-kms    registered drop-in point; NOT configured here -> fail closed

Unknown backend names, or a registered backend whose required key material is
missing, raise SecretStoreUnavailable — FAIL CLOSED, never a plaintext
fallback. The interface each drop-in must implement is `SecretStore` below;
docs/ONBOARDING.md §"Secret backends" documents the migration path.

LAZY RE-ENCRYPTION (Prompt 5 §7). When a ciphertext row was wrapped by a
keyring row that is no longer the ACTIVE key (pinned by SCAFFOLD_SECRET_KEYRING
or simply the newest row), a read first re-encrypts the row to the active key
SERVER-SIDE — one UPDATE whose plaintext exists only inside the statement — and
only then decrypts. If the re-encryption fails, the read FAILS CLOSED (503 via
the caller): we never hand out a value decrypted under a stale key, and never
silently keep insecure state.

ROTATION. `rotate_project_key(db, project_id, name)` creates a NEW keyring row
(server-generated key material) and re-encrypts every ciphertext row of ONE
project to it in a single statement per table — the old and new key material
never leave the database and are never returned. See docs/ONBOARDING.md for the
full lifecycle. Legacy per-variable value rotation (a NEW value under the
active key) stays on PATCH .../variables (unchanged, frozen).

HONEST LIMITATION (documented per the Phase 5 brief): pgcrypto symmetric
encryption with a database-resident key protects against value leakage through
Scaffold's own surface (API responses, logs, events, embeddings, prompts, dash-
board, SQL dumps of `public`) — anyone who can query `scaffold_secrets.keyring`
AND `environment_secrets` as the service role can decrypt. That is the same
trust tier as Supabase Vault's default key, but Vault's column-encryption
internals need superuser privileges this project's service role does not have
(verified against the live database — see docs/SCHEMA.md Phase 5). Upgrading to
an external KMS / Secret Manager later means implementing the SecretStore
protocol in this file; no route or service changes.

No LLM anywhere in this file (repo rule #3).
"""

from __future__ import annotations

import time
import uuid
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings

_SCHEMA = "scaffold_secrets"

# Registered backends. Anything else in SCAFFOLD_SECRET_BACKEND is refused at
# startup validation AND at use time (fail closed, twice).
KNOWN_BACKENDS = ("pgcrypto", "supabase-vault", "external-kms")


class SecretStoreUnavailable(RuntimeError):
    """Raised when the configured backend is unknown, unconfigured, or broken
    (missing pgcrypto keyring, failed re-encryption, KMS unreachable...).

    Fail-closed BY DESIGN: a broken secret store must never silently fall back
    to storing or returning a value in plaintext.
    """


class SecretStore(Protocol):
    """The drop-in interface for every secret backend (Prompt 5 §8).

    Implementations must keep the plaintext inside the request that carries it:
    never in a log, an event payload, a list endpoint, or any persistent store
    other than the backend's own encrypted form.
    """

    name: str

    def set_value(self, db: Session, environment_variable_id: uuid.UUID, value: str) -> None: ...

    def get_value(self, db: Session, environment_variable_id: uuid.UUID) -> str | None: ...

    def clear_value(self, db: Session, environment_variable_id: uuid.UUID) -> None: ...

    def store_ok(self, db: Session) -> bool: ...


def get_store() -> SecretStore:
    """Resolve the configured backend. Unknown -> SecretStoreUnavailable."""
    backend = (settings.scaffold_secret_backend or "pgcrypto").strip().lower()
    if backend == "pgcrypto":
        return PgcryptoSecretStore()
    if backend in ("supabase-vault", "external-kms"):
        # Registered drop-in points, not implemented on this engine. Fail
        # closed — a half-working backend is worse than a loud refusal.
        raise SecretStoreUnavailable(
            f"SCAFFOLD_SECRET_BACKEND={backend!r} is a registered drop-in point but is not "
            "configured on this engine — see docs/ONBOARDING.md 'Secret backends' for the "
            "implementation contract. Refusing to fall back to another backend (fail closed)."
        )
    raise SecretStoreUnavailable(
        f"unknown SCAFFOLD_SECRET_BACKEND {backend!r} — known backends: {', '.join(KNOWN_BACKENDS)}"
    )


# ---------------------------------------------------------------------------
# Default backend: pgcrypto (no external product required)
# ---------------------------------------------------------------------------


class PgcryptoSecretStore:
    """pgcrypto PGP symmetric encryption, keys generated + stored server-side."""

    name = "pgcrypto"

    # ------------------------------------------------------------------ keys

    def _keyring_clause(self) -> str:
        """SQL fragment resolving the ACTIVE wrapping key inside a statement.

        Pinned name (SCAFFOLD_SECRET_KEYRING) or the newest keyring row.
        """
        pinned = (settings.scaffold_secret_keyring or "").strip()
        if pinned:
            return (
                "(SELECT key_id FROM scaffold_secrets.keyring "
                "WHERE name = :keyring_name ORDER BY created_at DESC LIMIT 1)"
            )
        return (
            "(SELECT key_id FROM scaffold_secrets.keyring "
            "ORDER BY created_at DESC LIMIT 1)"
        )

    def _keyring_params(self) -> dict:
        pinned = (settings.scaffold_secret_keyring or "").strip()
        return {"keyring_name": pinned} if pinned else {}

    def active_key_id(self, db: Session) -> uuid.UUID | None:
        row = db.execute(
            text(
                "SELECT id FROM scaffold_secrets.keyring WHERE key_id = "
                + self._keyring_clause()
            ),
            self._keyring_params(),
        ).first()
        return row[0] if row else None

    # --------------------------------------------------------------- writes

    def set_value(self, db: Session, environment_variable_id: uuid.UUID, value: str) -> None:
        """Encrypt + upsert one secret value under the ACTIVE key. Single
        statement: the plaintext is only ever a bind parameter and the
        ciphertext column, never a table/column of its own, never returned to
        the client."""
        stmt = text(
            f"""
        INSERT INTO {_SCHEMA}.environment_secrets
            (environment_variable_id, encrypted, key_id, updated_at)
        SELECT :env_var_id,
               pgp_sym_encrypt(:value, k.key_id, 'cipher-algo=aes256'),
               k.id,
               now()
        FROM scaffold_secrets.keyring k
        WHERE k.key_id = {self._keyring_clause()}
        ON CONFLICT (environment_variable_id) DO UPDATE
        SET encrypted  = EXCLUDED.encrypted,
            key_id     = EXCLUDED.key_id,
            updated_at = now()
        """
        )
        params = {"env_var_id": environment_variable_id, "value": value, **self._keyring_params()}
        result = db.execute(stmt, params)
        if result.rowcount != 1:
            db.rollback()
            raise SecretStoreUnavailable(
                "secret store unavailable: no usable scaffold_secrets.keyring row "
                "(pgcrypto keyring missing or SCAFFOLD_SECRET_KEYRING names no row)"
            )

    def clear_value(self, db: Session, environment_variable_id: uuid.UUID) -> None:
        """Remove the stored value (DELETE /variables uses this to honor rule:
        no orphan ciphertext after metadata deletion)."""
        db.execute(
            text(f"DELETE FROM {_SCHEMA}.environment_secrets WHERE environment_variable_id = :id"),
            {"id": environment_variable_id},
        )

    # ---------------------------------------------------------------- reads

    def get_value(self, db: Session, environment_variable_id: uuid.UUID) -> str | None:
        """Decrypt one secret value server-side; None when no value is stored.

        LAZY RE-ENCRYPTION FIRST: a row wrapped by a non-active keyring row is
        re-encrypted to the active key (server-side, plaintext only inside the
        UPDATE statement) before decryption. Re-encryption failure raises —
        fail closed, never a value from stale key state.
        """
        row = db.execute(
            text(
                f"SELECT key_id FROM {_SCHEMA}.environment_secrets "
                "WHERE environment_variable_id = :env_var_id"
            ),
            {"env_var_id": environment_variable_id},
        ).first()
        if row is None:
            return None
        active = self.active_key_id(db)
        if active is None:
            raise SecretStoreUnavailable(
                "secret store unavailable: the active keyring row is missing"
            )
        if row.key_id != active:
            self.reencrypt_variable(db, environment_variable_id)

        stmt = text(
            f"""
        SELECT pgp_sym_decrypt(s.encrypted, k.key_id) AS value
        FROM {_SCHEMA}.environment_secrets s
        JOIN scaffold_secrets.keyring k ON k.id = s.key_id
        WHERE s.environment_variable_id = :env_var_id
        """
        )
        row = db.execute(stmt, {"env_var_id": environment_variable_id}).first()
        return row.value if row else None

    def reencrypt_variable(self, db: Session, environment_variable_id: uuid.UUID) -> None:
        """Re-wrap ONE ciphertext row under the ACTIVE key — server-side, one
        statement; the plaintext never leaves the database. Raises (fail
        closed) if pgcrypto is missing or the row's own key is unreadable."""
        stmt = text(
            f"""
        UPDATE {_SCHEMA}.environment_secrets s
        SET encrypted  = pgp_sym_encrypt(
                pgp_sym_decrypt(s.encrypted, oldk.key_id, 'cipher-algo=aes256'),
                newk.key_id,
                'cipher-algo=aes256'),
            key_id     = newk.id,
            updated_at = now()
        FROM scaffold_secrets.keyring oldk,
             scaffold_secrets.keyring newk
        WHERE s.environment_variable_id = :env_var_id
          AND oldk.id = s.key_id
          AND newk.key_id = {self._keyring_clause()}
        """
        )
        result = db.execute(stmt, {"env_var_id": environment_variable_id, **self._keyring_params()})
        if result.rowcount != 1:
            db.rollback()
            raise SecretStoreUnavailable(
                "secret store unavailable: lazy re-encryption failed "
                "(active keyring row missing or ciphertext undecryptable) — refusing to "
                "return a value under stale key state (fail closed)"
            )

    def rotate_project_key(self, db: Session, project_id: uuid.UUID, name: str | None = None) -> dict:
        """Replace the wrapping key for ONE project's ciphertext (Prompt 5 §7).

        Creates a NEW keyring row (key material generated INSIDE Postgres,
        never transiting the engine), re-encrypts every ciphertext row of the
        project to it server-side, and returns safe metadata (key NAME, row
        count) — never key material, never a value.

        Naming: `name` if given, else the pinned SCAFFOLD_SECRET_KEYRING name
        when that row does not exist yet, else 'rotated-<epoch>'. A name that
        already exists raises (409 at the route) — keys are never overwritten,
        because old ciphertext rows still reference their wrapping row.
        """
        pinned = (settings.scaffold_secret_keyring or "").strip()
        target_name = (name or "").strip()
        if not target_name:
            target_name = f"rotated-{int(time.time())}"

        exists = db.execute(
            text("SELECT 1 FROM scaffold_secrets.keyring WHERE name = :n"), {"n": target_name}
        ).first()
        if exists:
            raise SecretStoreUnavailable(
                f"keyring row {target_name!r} already exists — rotation never overwrites a "
                "key; choose a fresh name (fail closed)"
            )

        # New key material: generated server-side by pgcrypto.
        created = db.execute(
            text(
                "INSERT INTO scaffold_secrets.keyring (name, key_id) "
                "SELECT :n, encode(gen_random_bytes(32), 'hex') RETURNING id"
            ),
            {"n": target_name},
        ).first()
        if created is None:
            db.rollback()
            raise SecretStoreUnavailable(
                "secret store unavailable: could not create a keyring row (pgcrypto missing?)"
            )
        new_key_id = created[0]

        # Re-encrypt every ciphertext row of THIS project in one statement.
        result = db.execute(
            text(
                f"""
        UPDATE {_SCHEMA}.environment_secrets s
        SET encrypted  = pgp_sym_encrypt(
                pgp_sym_decrypt(s.encrypted, oldk.key_id, 'cipher-algo=aes256'),
                newk.key_id,
                'cipher-algo=aes256'),
            key_id     = newk.id,
            updated_at = now()
        FROM scaffold_secrets.keyring oldk, scaffold_secrets.keyring newk
        WHERE oldk.id = s.key_id AND newk.id = :new_key_id
          AND s.environment_variable_id IN (
              SELECT v.id FROM public.environment_variables v WHERE v.project_id = :pid)
        """
            ),
            {"new_key_id": new_key_id, "pid": project_id},
        )
        rows = result.rowcount or 0
        return {"keyring_name": target_name, "keyring_id": str(new_key_id), "rows_reencrypted": rows}

    # ------------------------------------------------------------ diagnostics

    def store_ok(self, db: Session) -> bool:
        """True when the ciphertext store is usable (pgcrypto + keyring present).
        Used by tests and by the endpoints' 503 diagnostics — never by reads."""
        try:
            db.execute(text("SELECT 1 FROM scaffold_secrets.keyring LIMIT 1")).first()
            return True
        except Exception:
            db.rollback()
            return False


# ---------------------------------------------------------------------------
# Backward-compatible module-level API (Phase 5 callers, unchanged signatures)
# ---------------------------------------------------------------------------


def set_value(db: Session, environment_variable_id: uuid.UUID, value: str) -> None:
    get_store().set_value(db, environment_variable_id, value)


def clear_value(db: Session, environment_variable_id: uuid.UUID) -> None:
    get_store().clear_value(db, environment_variable_id)


def get_value(db: Session, environment_variable_id: uuid.UUID) -> str | None:
    return get_store().get_value(db, environment_variable_id)


def store_ok(db: Session) -> bool:
    """True when the CONFIGURED backend is usable. Unknown/unconfigured
    backends are NOT usable — False (tests skip loudly, routes 503)."""
    try:
        return get_store().store_ok(db)
    except SecretStoreUnavailable:
        return False
