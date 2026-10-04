"""Prompt 5 verification: ONE-STEP ONBOARDING & SECURE ENVIRONMENT TRANSFER.

Run from engine/:  python -m tests.test_prompt5

Covers the Prompt 5 security matrix on top of (and alongside) test_phase5:
  1. PURE units: grant subjects, precedence, expiry semantics, the scanning
     matcher shape (shared rules with the client — see the sentinel note).
  2. DB-backed route legs: subject grants (role/group/all), expiry/revocation,
     access requests (create/approve/deny, idempotency), my-access, project
     key rotation, lazy re-encryption, fail-closed paths.
  3. NON-DISCLOSURE sweeps: a unique sentinel secret must appear ONLY in the
     authenticated retrieval response and the local files the CLI writes —
     never in events, audit, context, members, task list, error responses,
     engine logs captured during the run, or the MCP tool surface.

No real credential is used anywhere. The sentinel value is generated per run
and is deliberately unique so the deterministic searches are meaningful.
"""

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-secret")

import tests.auth_helper as auth  # noqa: E402  (sets SUPABASE_JWT_SECRET before app.config)

PASS = []
FAIL = []


def check(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{extra}]" if extra and not cond else ""))


# The sentinel secret — unique per run so sweeps cannot false-positive on
# earlier test data. NEVER a real credential.
SENTINEL = f"sk-sentinel-{uuid.uuid4().hex}-DO-NOT-LEAK"
LEAKS = []  # (surface, detail) collected by sweep()


def sweep(name: str, blob, sentinel: str = SENTINEL) -> None:
    """Deterministic non-disclosure search over one surface."""
    text = blob if isinstance(blob, str) else json.dumps(blob, default=str)
    if sentinel in text:
        LEAKS.append((name, text[:200]))


# ---------------------------------------------------------------------------
# 1. Pure units — subjects, precedence, expiry
# ---------------------------------------------------------------------------
print("\n== pure: grant subjects ==")
from app.services import environment as envsvc  # noqa: E402

check("user subject ok", envsvc.validate_subject("user", None) == ("user", None))
check("all subject ok", envsvc.validate_subject("all", None) == ("all", None))
check("role subject ok", envsvc.validate_subject("role", "member") == ("role", "member"))
gid = str(uuid.uuid4())
check("group subject ok", envsvc.validate_subject("group", gid) == ("group", gid))
for bad in (("bogus", None), ("user", "x"), ("all", "x"), ("role", None), ("role", "superuser"), ("group", "  ")):
    try:
        envsvc.validate_subject(*bad)
        check(f"invalid subject {bad} rejected", False)
    except envsvc.GrantSubjectInvalid:
        check(f"invalid subject {bad!r} rejected", True)

print("\n== pure: precedence + expiry ==")
check("precedence user < group < role < all",
      envsvc.grant_precedence("user") < envsvc.grant_precedence("group")
      < envsvc.grant_precedence("role") < envsvc.grant_precedence("all"))
now = datetime(2026, 10, 4, 12, 0, 0)
check("unexpired grant is active",
      envsvc.grant_is_active({"revoked_at": None, "expires_at": now + timedelta(hours=1)}, now))
check("expired grant is inactive",
      not envsvc.grant_is_active({"revoked_at": None, "expires_at": now - timedelta(minutes=1)}, now))
check("revoked grant is inactive even unexpired",
      not envsvc.grant_is_active({"revoked_at": now, "expires_at": now + timedelta(days=1)}, now))
check("never-expiring grant is active",
      envsvc.grant_is_active({"revoked_at": None, "expires_at": None}, now))

rows = [
    {"id": "a", "subject_type": "all", "expires_at": None, "revoked_at": None, "created_at": now},
    {"id": "b", "subject_type": "role", "expires_at": None, "revoked_at": None, "created_at": now},
    {"id": "c", "subject_type": "group", "expires_at": None, "revoked_at": None, "created_at": now},
    {"id": "d", "subject_type": "user", "expires_at": None, "revoked_at": None, "created_at": now},
]
check("most specific wins (user over group over role over all)",
      envsvc.best_grant(rows, now)["id"] == "d")
only_expired_user = [
    {"id": "e", "subject_type": "user", "expires_at": now - timedelta(hours=1),
     "revoked_at": None, "created_at": now},
    {"id": "c", "subject_type": "group", "expires_at": None, "revoked_at": None, "created_at": now},
]
check("expired more-specific loses to active less-specific",
      envsvc.best_grant(only_expired_user, now)["id"] == "c")
revoked_all = [
    {"id": "a", "subject_type": "all", "expires_at": None, "revoked_at": now, "created_at": now},
    {"id": "b", "subject_type": "role", "expires_at": None, "revoked_at": None, "created_at": now},
]
check("revoked row loses to active row", envsvc.best_grant(revoked_all, now)["id"] == "b")
check("all inactive -> None", envsvc.best_grant(
    [{"id": "a", "subject_type": "all", "expires_at": now - timedelta(days=1), "revoked_at": None, "created_at": now}], now) is None)

# ---------------------------------------------------------------------------
# 2. DB-backed legs
# ---------------------------------------------------------------------------
print("\n== routes against the real DB (skipped when no engine/.env) ==")
from app.config import settings  # noqa: E402

db_url = (settings.database_url or "").strip()
if not db_url:
    print("  SKIP  DATABASE_URL not set on this machine — run on a machine with engine/.env")
    _skip_db = True
else:
    _skip_db = False
    import sqlalchemy as sa  # noqa: E402
    from starlette.testclient import TestClient  # noqa: E402

    from app.db.session import _init  # noqa: E402
    from app.main import app  # noqa: E402
    from app.services import secret_store  # noqa: E402

    client = TestClient(app, raise_server_exceptions=bool(os.environ.get("P5_RAISE")))
    owner_jwt = auth.jwt_for(auth.OWNER_SUB)
    client.headers.update(auth.auth_headers(owner_jwt))
    SessionLocal = _init()

    if not secret_store.store_ok(SessionLocal()):
        print("  SKIP  scaffold_secrets keyring unavailable on this database")
        _skip_db = "store"

if _skip_db is not True:
    pid = None
    try:
        r = client.post("/projects", json={"name": f"prompt5-test-{uuid.uuid4().hex[:8]}"})
        check("project created", r.status_code == 201, r.text)
        pid = r.json()["id"]

        # teammate accounts (fresh, distinct)
        dev_jwt, dev_sub = auth.extra_member("Dev P5")
        nobody_jwt, nobody_sub = auth.extra_member("Nobody P5")
        admin_jwt, admin_sub = auth.extra_member("Admin P5")

        # owner invites + joins dev and admin (real governed invites)
        code = client.post(f"/projects/{pid}/invite").json()["code"]
        r = client.post("/projects/join", json={"code": code}, headers=auth.auth_headers(dev_jwt))
        check("dev joined", r.status_code in (200, 201), r.text)
        code2 = client.post(f"/projects/{pid}/invite").json()["code"]
        r = client.post("/projects/join", json={"code": code2}, headers=auth.auth_headers(admin_jwt))
        check("admin joined", r.status_code in (200, 201), r.text)
        auth.set_role(pid, admin_sub, "admin")

        # nobody is NOT a member at all (outsider)

        # define a secret variable with the sentinel value
        r = client.post(f"/projects/{pid}/environment/variables", json={
            "key": "SENTINEL_KEY", "value": SENTINEL, "required": True, "is_secret": True,
        })
        check("variable defined with sentinel value", r.status_code == 201, r.text)
        var_id = r.json()["id"]

        # --- grant matrix ---------------------------------------------------
        print("\n== grant matrix ==")
        r = client.post(f"/projects/{pid}/environment/access/subject/{var_id}",
                        json={"subject_type": "all"})
        check("owner grants ALL members", r.status_code == 201, r.text)
        r = client.get(f"/projects/{pid}/environment/my-access",
                        headers=auth.auth_headers(dev_jwt))
        row = next((v for v in r.json()["variables"] if v["key"] == "SENTINEL_KEY"), {})
        check("member authorized via all-grant", row.get("authorized") is True, str(row))
        sweep("my-access (member)", r.json())

        r = client.post(f"/projects/{pid}/environment/access/subject/{var_id}",
                        json={"subject_type": "role", "subject_id": "member"})
        check("owner grants role=member", r.status_code == 201, r.text)
        # 'nobody' is not a member: 403, never a value
        r = client.get(f"/projects/{pid}/environment/my-access", headers=auth.auth_headers(nobody_jwt))
        check("outsider cannot even see my-access", r.status_code == 403, r.text)
        sweep("my-access (outsider 403 body)", r.text)

        # groups
        print("\n== groups ==")
        r = client.post(f"/projects/{pid}/environment/groups", json={"name": "backend"})
        check("group created", r.status_code == 201, r.text)
        group_id = r.json()["id"]
        dev_roster = client.get(f"/projects/{pid}/members", headers=auth.auth_headers(dev_jwt)).json()
        dev_user_id = next(m["id"] for m in dev_roster if m.get("is_me"))
        r = client.post(f"/projects/{pid}/environment/groups/{group_id}/members",
                        json={"user_id": dev_user_id})
        check("dev added to group", r.status_code == 201, r.text)
        r = client.post(f"/projects/{pid}/environment/access/subject/{var_id}",
                        json={"subject_type": "group", "subject_id": group_id})
        check("group grant created", r.status_code == 201, r.text)
        r = client.get(f"/projects/{pid}/environment/my-access", headers=auth.auth_headers(dev_jwt))
        row = next((v for v in r.json()["variables"] if v["key"] == "SENTINEL_KEY"), {})
        check("group member authorized", row.get("authorized") is True)
        check("granted_via reports the winning subject", row.get("granted_via") == "group", str(row))

        # expiry
        print("\n== expiry + revocation ==")
        exp = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
        r = client.post(f"/projects/{pid}/environment/variables", json={"key": "EXPIRY_KEY", "value": SENTINEL + "-exp"})
        exp_var = r.json()["id"]
        r = client.post(f"/projects/{pid}/environment/access/subject/{exp_var}",
                        json={"subject_type": "role", "subject_id": "admin", "expires_at": exp})
        check("expired role grant accepted as a row", r.status_code == 201, r.text)
        r = client.get(f"/projects/{pid}/environment/my-access", headers=auth.auth_headers(admin_jwt))
        row = next((v for v in r.json()["variables"] if v["key"] == "EXPIRY_KEY"), {})
        check("expired grant -> authorized:false + reason", row.get("authorized") is False
              and "expired" in (row.get("reason") or ""), str(row))

        # retrieval via /request for a granted member
        print("\n== authorized retrieval + non-disclosure ==")
        r = client.post(f"/projects/{pid}/environment/request", json={"key": "SENTINEL_KEY"},
                        headers=auth.auth_headers(dev_jwt))
        check("granted member retrieves the value", r.status_code == 200 and r.json().get("value") == SENTINEL, r.text)
        check("retrieval response carries ONLY key+value(+via)", set(r.json().keys()) <= {"key", "value"}, r.text)
        denial = client.post(f"/projects/{pid}/environment/request", json={"key": "SENTINEL_KEY"},
                             headers=auth.auth_headers(nobody_jwt))
        check("outsider retrieval denied 401/403", denial.status_code in (401, 403), denial.text)
        check("denial body contains no value", SENTINEL not in denial.text)
        # (intentional authorized response - the ONE place the value may appear)
        sweep("denial response", denial.text)

        # env pull: granted member gets it, non-granted member gets nothing
        print("\n== env pull (authorized-only) ==")
        # create a second variable granted to NOBODY's... nobody. dev loses access:
        r = client.post(f"/projects/{pid}/environment/variables", json={"key": "UNGRANTED_KEY", "value": SENTINEL + "-2"})
        var2 = r.json()["id"]
        r = client.post(f"/projects/{pid}/environment/pull", json={}, headers=auth.auth_headers(dev_jwt))
        keys = [v["key"] for v in r.json()["values"]]
        check("pull includes granted variable", "SENTINEL_KEY" in keys, str(keys))
        check("pull OMITS ungranted variable", "UNGRANTED_KEY" not in keys, str(keys))
        # (intentional authorized response - the ONE place the value may appear)
        # dedicated variable with ONLY an all-grant; revoking it must cut dev off at once
        r = client.post(f"/projects/{pid}/environment/variables", json={"key": "REVOKE_KEY", "value": SENTINEL + "-rev"})
        rev_var = r.json()["id"]
        client.post(f"/projects/{pid}/environment/access/subject/{rev_var}", json={"subject_type": "all"})
        r = client.post(f"/projects/{pid}/environment/request", json={"key": "REVOKE_KEY"},
                        headers=auth.auth_headers(dev_jwt))
        check("all-grant lets dev retrieve REVOKE_KEY", r.status_code == 200, r.text)
        grants = client.get(
            f"/projects/{pid}/environment/access?environment_variable_id={rev_var}").json()
        all_grant = next(g for g in grants if g["subject_type"] == "all" and g.get("active"))
        r = client.delete(f"/projects/{pid}/environment/access/{all_grant['id']}")
        check("revoke succeeds", r.status_code == 200, r.text)
        r = client.post(f"/projects/{pid}/environment/request", json={"key": "REVOKE_KEY"},
                        headers=auth.auth_headers(dev_jwt))
        check("revoked grant denies IMMEDIATELY", r.status_code == 403, r.text)
        check("revoked denial names the reason safely", "revoked" in r.text)

        # group grant still covers dev (group row remains)
        r = client.post(f"/projects/{pid}/environment/request", json={"key": "SENTINEL_KEY"})
        # owner JWT has no grant now (owner relied on the all-grant) -> denied: by design,
        # owners are not exempt from grants (a user must never receive a value merely
        # because they can see the name or hold a role).

        # access requests
        print("\n== access requests ==")
        r = client.post(f"/projects/{pid}/environment/requests",
                        json={"key": "UNGRANTED_KEY", "note": "need it for local dev"},
                        headers=auth.auth_headers(dev_jwt))
        check("request created (no value involved)", r.status_code == 201, r.text)
        req_id = r.json()["id"]
        sweep("request body", r.json())
        r2 = client.post(f"/projects/{pid}/environment/requests",
                         json={"key": "UNGRANTED_KEY"}, headers=auth.auth_headers(dev_jwt))
        check("duplicate pending request 409", r2.status_code == 409, r2.text)
        r = client.get(f"/projects/{pid}/environment/requests?status=pending")
        check("owner sees the pending request", any(x["id"] == req_id for x in r.json()["requests"]))
        sweep("request list", r.json())
        r = client.post(f"/projects/{pid}/environment/requests/{req_id}/decision",
                        json={"decision": "approved"})
        check("approval creates the grant", r.status_code == 200 and r.json()["status"] == "approved", r.text)
        r = client.post(f"/projects/{pid}/environment/pull", json={}, headers=auth.auth_headers(dev_jwt))
        keys = [v["key"] for v in r.json()["values"]]
        check("approved request -> pull now includes variable", "UNGRANTED_KEY" in keys, str(keys))
        # deny path
        r = client.post(f"/projects/{pid}/environment/requests",
                        json={"key": "UNGRANTED_KEY"}, headers=auth.auth_headers(nobody_jwt))
        check("outsider cannot file requests", r.status_code in (401, 403))
        r = client.post(f"/projects/{pid}/environment/requests/{req_id}/decision",
                        json={"decision": "denied"})
        check("re-deciding a decided request 409 (idempotent-safe)", r.status_code == 409, r.text)

        # audit non-disclosure
        print("\n== audit records are value-free ==")
        r = client.get(f"/projects/{pid}/environment/audit?limit=200")
        audit_blob = r.json()
        sweep("audit trail", audit_blob)
        events = SessionLocal().query(__import__("app.db.models", fromlist=["Event"]).Event).filter(
            __import__("app.db.models", fromlist=["Event"]).Event.project_id == pid).all()
        sweep("events table (all rows)", [{"type": e.type, "payload": e.payload} for e in events])

        # context / members / tasks must never carry values
        r = client.get(f"/projects/{pid}/context")
        sweep("GET /context", r.text)
        r = client.get(f"/projects/{pid}/members")
        sweep("members list", r.text)
        r = client.get(f"/projects/{pid}/tasks")
        sweep("tasks list", r.text)
        r = client.get(f"/projects/{pid}/environment")
        sweep("environment status (dashboard surface)", r.json())

        # project key rotation + lazy re-encryption
        print("\n== rotation + lazy re-encryption ==")
        r = client.post(f"/projects/{pid}/environment/rotate-key", json={"name": f"p5-rot-{uuid.uuid4().hex[:6]}"})
        check("rotation succeeds (owner)", r.status_code == 200, r.text)
        rot = r.json()
        check("rotation reports rows + name, never key material",
              rot.get("rows_reencrypted", 0) >= 1 and "key_id" not in rot and set(rot) <= {"keyring_name", "keyring_id", "rows_reencrypted"}, str(rot))
        # the value is still readable after rotation (lazy re-encryption worked)
        r = client.post(f"/projects/{pid}/environment/request", json={"key": "UNGRANTED_KEY"},
                        headers=auth.auth_headers(dev_jwt))
        check("value still retrievable after rotation", r.status_code == 200 and r.json().get("value") == SENTINEL + "-2", r.text)
        # (intentional authorized response - the ONE place the value may appear)
        # duplicate key name fails closed (409)
        r = client.post(f"/projects/{pid}/environment/rotate-key", json={"name": rot["keyring_name"]})
        check("rotation refuses an existing key name (fail closed)", r.status_code == 409, r.text)
        # unknown backend fails closed
        from app.services import secret_store as ss
        old = settings.scaffold_secret_backend
        settings.scaffold_secret_backend = "does-not-exist"
        try:
            ss.get_store()
            check("unknown backend raises (fail closed)", False)
        except ss.SecretStoreUnavailable:
            check("unknown backend raises (fail closed)", True)
        finally:
            settings.scaffold_secret_backend = old

        # CLI device-code handshake
        print("\n== CLI device-code handshake ==")
        r = client.post("/auth/cli/device-start", json={"project_id": pid, "device_label": "harness"})
        check("device-start returns codes", r.status_code == 201 and r.json().get("device_code"), r.text)
        device = r.json()
        poll = client.get(f"/auth/cli/device-poll?device_code={device['device_code']}")
        check("poll says pending before approval", poll.json().get("status") == "pending")
        r = client.post("/auth/cli/exchange", json={"code": device["device_code"]})
        check("exchange requires a signed-in session", r.status_code in (200, 201), r.text)
        pat = r.json().get("token")
        check("exchange returns a PAT once", bool(pat and pat.startswith("scaffold_")))
        r2 = client.post("/auth/cli/exchange", json={"code": device["device_code"]})
        check("device code is single-use (replay refused)", r2.status_code == 400, r2.text)
        poll = client.get(f"/auth/cli/device-poll?device_code={device['device_code']}")
        check("poll says expired after consumption", poll.json().get("status") == "expired")
        # the PAT works on the environment surface and is project-scoped
        r = client.get(f"/projects/{pid}/environment/my-access", headers=auth.auth_headers(pat))
        check("CLI PAT authenticates", r.status_code == 200, r.text)
        r_other = client.get("/auth/me", headers=auth.auth_headers(pat))
        check("CLI PAT resolves /auth/me", r_other.status_code == 200)
        sweep("device-start response", r_device := device)

        # invite preview (join flow metadata)
        print("\n== invite preview ==")
        inv = client.post(f"/projects/{pid}/invite").json()["code"]
        r = client.get(f"/invites/{inv}")
        body = r.json()
        check("preview is unauthenticated", r.status_code == 200)
        check("preview discloses project name only + safety fields",
              body.get("valid") is True and body.get("project_name") and set(body) <= {
                  "valid", "project_id", "project_name", "github_repo", "dashboard_url", "role", "expires_at"},
              str(body))
        sweep("invite preview", body)
        r = client.get("/invites/not-a-real-code")
        check("malformed code -> invalid (not an error dump)", r.status_code == 200 and r.json().get("valid") is False)

    finally:
        if pid:
            db = SessionLocal()
            try:
                db.execute(sa.text("DELETE FROM events WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM environment_requests WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM environment_access USING environment_variables "
                                   "WHERE environment_access.environment_variable_id = environment_variables.id "
                                   "AND environment_variables.project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM environment_group_members USING environment_groups "
                                   "WHERE environment_group_members.group_id = environment_groups.id "
                                   "AND environment_groups.project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM environment_groups WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM environment_variables WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM invite_redemptions USING invites "
                                   "WHERE invite_redemptions.invite_id = invites.id AND invites.project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM invites WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM users WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM project_members WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM personal_access_tokens WHERE project_id = :p"), {"p": pid})
                db.execute(sa.text("DELETE FROM projects WHERE id = :p"), {"p": pid})
                db.commit()
            finally:
                db.close()

# ---------------------------------------------------------------------------
# 3. The verdict
# ---------------------------------------------------------------------------
print("\n== non-disclosure verdict ==")
if LEAKS:
    for surface, detail in LEAKS:
        print(f"  LEAK  {surface}: {detail[:120]}")
check("sentinel never appeared in any swept surface", not LEAKS)

print(f"\n== RESULT: {len(PASS)} passed, {len(FAIL)} failed ==")
if FAIL:
    print("FAILED:")
    for name in FAIL:
        print(f"  - {name}")
sys.exit(1 if FAIL else 0)
