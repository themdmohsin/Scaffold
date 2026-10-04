"""Prompt 5 CLEAN-MACHINE end-to-end harness.

Run from engine/:  python -m tests.test_prompt5_e2e

Boots a REAL engine (uvicorn on a free loopback port, real Postgres from
engine/.env) and drives the REAL `scaffold` CLI (the OpenCode fork, run with
bun) as a teammate on a "clean machine": a brand-new HOME / config dir and a
brand-new git repo. The harness plays the BROWSER in the device-code hop
(signed-in Supabase JWT -> join + /auth/cli/exchange -> loopback callback),
because no real browser/Supabase session exists in CI.

Proves:  invite -> join -> authentication -> .scaffold/project.json ->
env status -> env request -> approval -> env pull -> scaffold run -- <cmd>,
plus: non-granted user gets nothing, revocation, rotation, pre-commit guard,
and a NON-DISCLOSURE sweep of every surface for a per-run sentinel secret.

No real credential is used; the sentinel is random per run. Needs: bun, git,
node, engine/.env with DATABASE_URL + the schema applied.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parents[1]
ROOT = ENGINE_DIR.parent
sys.path.insert(0, str(ENGINE_DIR))
os.environ.setdefault("GITHUB_WEBHOOK_SECRET", "test-secret")

import tests.auth_helper as auth  # noqa: E402  (sets SUPABASE_JWT_SECRET before app.config)

PASS: list[str] = []
FAIL: list[str] = []
SKIPPED = False


def check(name: str, cond: bool, extra: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{extra}]" if extra and not cond else ""))


SENTINEL = f"sk-e2e-sentinel-{uuid.uuid4().hex}-DO-NOT-LEAK"
SENTINEL_2 = f"sk-e2e-other-{uuid.uuid4().hex}-DO-NOT-LEAK"
SURFACES: list[tuple[str, str]] = []  # (name, text) every place the sentinel must NOT be


def surface(name: str, text) -> None:
    SURFACES.append((name, text if isinstance(text, str) else json.dumps(text, default=str)))


# --------------------------------------------------------------------------- env
from app.config import settings  # noqa: E402

if not (settings.database_url or "").strip():
    print("SKIP  DATABASE_URL not set - run on a machine with engine/.env")
    sys.exit(0)

BUN = shutil.which("bun")
if BUN and BUN.lower().endswith((".cmd", ".bat", ".ps1")):
    # npm's bun.cmd shim re-parses arguments through cmd.exe (splits on && and |); use the real exe.
    _real = Path(BUN).parent / "node_modules" / "bun" / "bin" / "bun.exe"
    BUN = str(_real) if _real.exists() else BUN
GIT = shutil.which("git")
if not BUN or not GIT:
    print("SKIP  bun and git are required for the clean-machine harness")
    sys.exit(0)

CLI = ROOT / "opencode-plugin" / "opencode" / "packages" / "opencode" / "src" / "index.ts"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = free_port()
ENGINE_URL = f"http://127.0.0.1:{PORT}"
DASHBOARD = "http://dashboard.p5.test"
TMP = Path(tempfile.mkdtemp(prefix="scaffold-p5-e2e-"))
ENGINE_LOG = TMP / "engine.log"


def http(method: str, url: str, body=None, headers=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            return resp.status, raw
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def api(method, path, body=None, jwt=None, token=None):
    bearer = token or jwt
    status, raw = http(method, ENGINE_URL + path, body, {"Authorization": f"Bearer {bearer}"} if bearer else None)
    try:
        return status, json.loads(raw) if raw else None, raw
    except ValueError:
        return status, None, raw


def clean_env(home: Path, extra: dict | None = None) -> dict:
    """A 'clean machine' environment: fresh HOME/config, no inherited SCAFFOLD_*."""
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("SCAFFOLD_", "OPENCODE", "SUPABASE_", "DATABASE_"))}
    cfg = home / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    keep.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "APPDATA": str(home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "XDG_CONFIG_HOME": str(cfg),
            "XDG_DATA_HOME": str(home / "data"),
            "XDG_CACHE_HOME": str(home / "cache"),
            "XDG_STATE_HOME": str(home / "state"),
            "SCAFFOLD_CONFIG_DIR": str(cfg / "scaffold"),
            "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
        }
    )
    keep.update(extra or {})
    return keep


def cli(args: list[str], cwd: Path, env: dict, timeout=120) -> subprocess.CompletedProcess:
    return subprocess.run([BUN, "run", str(CLI), *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


OUTPUTS: list[tuple[str, str]] = []


def run_cli(label: str, args: list[str], cwd: Path, env: dict, timeout=120) -> subprocess.CompletedProcess:
    r = cli(args, cwd, env, timeout)
    OUTPUTS.append((f"CLI {label} stdout", r.stdout))
    OUTPUTS.append((f"CLI {label} stderr", r.stderr))
    return r


def new_repo(name: str, env: dict) -> Path:
    d = TMP / name
    d.mkdir(parents=True)
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"], ["config", "core.autocrlf", "false"]):
        subprocess.run([GIT, *args], cwd=d, env=env, check=True)
    return d


def join_as(label: str, jwt: str, invite_code: str, repo: Path, env: dict, *, expect_ok=True):
    """Run `scaffold join` and play the browser. Returns (token, completed-process)."""
    link = f"{DASHBOARD}/join/{invite_code}?engine={ENGINE_URL}"
    proc = subprocess.Popen(
        [BUN, "run", str(CLI), "join", link, "--no-browser"],
        cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    lines: list[str] = []
    found = threading.Event()
    box: dict = {}

    def pump():
        for line in proc.stdout:  # type: ignore[union-attr]
            lines.append(line)
            m = re.search(r"/cli-auth#(\S+)", line)
            if m:
                box["fragment"] = m.group(1)
                found.set()

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    ok = found.wait(timeout=90)
    check(f"{label}: join prints a sign-in URL", ok, "".join(lines)[-300:])
    if not ok:
        proc.kill()
        print("  join output:", "".join(lines)[-400:])
        raise SystemExit(1)
    from urllib.parse import parse_qs

    frag = {k: v[0] for k, v in parse_qs(box["fragment"]).items()}
    check(f"{label}: sign-in URL carries state + loopback port + device code", all(k in frag for k in ("state", "port", "device_code", "user_code")))
    # --- the BROWSER leg (signed-in Supabase session) ---
    st, _, raw = api("POST", "/projects/join", {"code": frag["invite"]}, jwt=jwt)
    check(f"{label}: browser accepts the invite", st in (200, 201), raw[:200])
    st, body, raw = api("POST", "/auth/cli/exchange", {"code": frag["device_code"]}, jwt=jwt)
    check(f"{label}: browser exchanges the device code for a PAT", st == 201 and body and body["token"].startswith("scaffold_"), raw[:200])
    token = body["token"]
    cb = f"http://127.0.0.1:{frag['port']}/callback"
    st, _ = http("POST", cb, {"state": "wrong-state", "token": token}, {"Origin": DASHBOARD})
    check(f"{label}: loopback refuses a wrong state", st == 400)
    st, _ = http("POST", cb, {"state": frag["state"], "token": token}, {"Origin": "http://evil.example"})
    check(f"{label}: loopback refuses a foreign Origin", st == 403)
    st, _ = http("POST", cb, {"state": frag["state"], "token": token}, {"Origin": DASHBOARD})
    check(f"{label}: loopback accepts the real approval", st == 204)
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
    t.join(timeout=5)
    out, err = "".join(lines), ""
    OUTPUTS.append((f"CLI {label} join stdout", out))
    OUTPUTS.append((f"CLI {label} join stderr", err))
    check(f"{label}: join exits 0", proc.returncode == 0, (out + err)[-400:])
    check(f"{label}: join never prints the PAT", token not in out and token not in err)
    return token, (out, err)


# --------------------------------------------------------------------------- engine
engine_proc = None
pid = None
try:
    env = {**os.environ, "SCAFFOLD_DASHBOARD_URL": DASHBOARD, "SCAFFOLD_RATE_LIMIT_ENABLED": "0", "PYTHONIOENCODING": "utf-8"}
    logf = open(ENGINE_LOG, "w", encoding="utf-8")
    engine_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "info"],
        cwd=ENGINE_DIR, env=env, stdout=logf, stderr=subprocess.STDOUT,
    )
    up = False
    for _ in range(80):
        try:
            if http("GET", f"{ENGINE_URL}/health", timeout=2)[0] == 200:
                up = True
                break
        except Exception:
            time.sleep(0.5)
    check("engine boots on a free loopback port", up)
    if not up:
        raise SystemExit(1)

    owner = auth.jwt_for(auth.OWNER_SUB)
    alice_jwt, alice_sub = auth.extra_member("Alice E2E")
    bob_jwt, bob_sub = auth.extra_member("Bob E2E")

    # ---------------------------------------------------------------- owner setup
    print("\n== owner: project, variables, grants, invite ==")
    st, proj, raw = api("POST", "/projects", {"name": f"p5-e2e-{uuid.uuid4().hex[:8]}"}, jwt=owner)
    check("owner creates project", st == 201, raw[:200])
    pid = proj["id"]
    st, v1, _ = api("POST", f"/projects/{pid}/environment/variables", {"key": "GRANTED_KEY", "value": SENTINEL, "required": True, "is_secret": True}, jwt=owner)
    st2, v2, _ = api("POST", f"/projects/{pid}/environment/variables", {"key": "UNGRANTED_KEY", "value": SENTINEL_2, "is_secret": True}, jwt=owner)
    check("owner defines two secret variables", st == 201 and st2 == 201)
    st, inv, _ = api("POST", f"/projects/{pid}/invite", {"max_uses": 5}, jwt=owner)
    code = inv["code"]
    # Alice and Bob must be project members BEFORE group wiring; the browser leg does the join,
    # so the group/grant is created after Alice has joined (below).

    # ---------------------------------------------------------------- Alice joins (clean machine)
    print("\n== clean machine: alice joins ==")
    alice_home = TMP / "alice-home"
    aenv = clean_env(alice_home)
    alice_repo = new_repo("alice-repo", aenv)
    token_a, _ = join_as("alice", alice_jwt, code, alice_repo, aenv)
    binding_path = alice_repo / ".scaffold" / "project.json"
    check("binding file written", binding_path.exists())
    binding_text = binding_path.read_text(encoding="utf-8") if binding_path.exists() else ""
    binding = json.loads(binding_text or "{}")
    check("binding is bound to the invite's project", binding.get("project_id") == pid)
    check("binding is secret-free (no token, no secret value)", token_a not in binding_text and "scaffold_" not in binding_text and SENTINEL not in binding_text)
    check("binding holds engine + dashboard URLs only", set(binding) <= {"version", "project_id", "engine_url", "dashboard_url", "project_name", "enforce_contracts"})
    cfgdir = alice_home / "config" / "scaffold"
    stored = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in cfgdir.glob("*") if p.is_file()) if cfgdir.exists() else ""
    check("credential stored outside the repo (OS store or restricted file)", cfgdir.exists() and any(cfgdir.iterdir()))
    check("PAT is not stored in plaintext by the native store", (not (cfgdir / "credentials.dpapi.json").exists()) or token_a not in stored)
    repo_blob = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in alice_repo.rglob("*") if p.is_file() and ".git" + os.sep not in str(p))
    check("PAT appears nowhere in the repo working tree", token_a not in repo_blob)
    check(".env.scaffold is git-ignored after join", ".env.scaffold" in (alice_repo / ".gitignore").read_text(encoding="utf-8"))

    # owner wires the grant now that Alice is a member: group 'crew' (alice only) -> GRANTED_KEY
    st, roster, _ = api("GET", f"/projects/{pid}/members", jwt=owner)
    alice_uid = next(m["id"] for m in roster if "Alice" in (m.get("name") or ""))
    st, grp, _ = api("POST", f"/projects/{pid}/environment/groups", {"name": "crew"}, jwt=owner)
    check("owner creates group", st == 201)
    api("POST", f"/projects/{pid}/environment/groups/{grp['id']}/members", {"user_id": alice_uid}, jwt=owner)
    st, g, raw = api("POST", f"/projects/{pid}/environment/access/subject/{v1['id']}", {"subject_type": "group", "subject_id": grp["id"]}, jwt=owner)
    check("owner grants GRANTED_KEY to the group", st == 201, raw[:200])

    # ---------------------------------------------------------------- env status / request / approve
    print("\n== alice: env status / template / request ==")
    r = run_cli("alice status", ["env", "status"], alice_repo, aenv)
    check("env status exits 0", r.returncode == 0, r.stderr[-300:])
    check("status shows GRANTED_KEY as granted", re.search(r"GRANTED_KEY\s+granted", r.stdout) is not None, r.stdout)
    check("status shows UNGRANTED_KEY as not granted", re.search(r"UNGRANTED_KEY\s+not granted", r.stdout) is not None, r.stdout)
    r = run_cli("alice template", ["env", "template"], alice_repo, aenv)
    check("env template lists names only", "GRANTED_KEY=" in r.stdout and "UNGRANTED_KEY=" in r.stdout and SENTINEL not in r.stdout)
    r = run_cli("alice request", ["env", "request", "UNGRANTED_KEY", "--note", "e2e"], alice_repo, aenv)
    check("env request exits 0", r.returncode == 0, r.stderr[-300:])
    r = run_cli("alice status2", ["env", "status"], alice_repo, aenv)
    check("status now shows UNGRANTED_KEY as requested", re.search(r"UNGRANTED_KEY\s+requested", r.stdout) is not None, r.stdout)
    st, queue, _ = api("GET", f"/projects/{pid}/environment/requests?status=pending", jwt=owner)
    req = next((x for x in queue["requests"] if x["key"] == "UNGRANTED_KEY"), None)
    check("owner sees the pending request", req is not None)
    surface("pending request list", queue)

    # ---------------------------------------------------------------- run BEFORE pull: nothing written
    print("\n== alice: scaffold run -- <cmd> (no file) ==")
    probe = (
        "const v=process.env.GRANTED_KEY||'';"
        "process.stdout.write(v.startsWith('sk-e2e-sentinel-')&&!process.env.SCAFFOLD_TOKEN?'INJECTED_OK':'INJECTED_BAD');"
        "process.exit(7)"
    )
    before = sorted(p.name for p in alice_repo.iterdir())
    r = run_cli("alice run", ["run", "--", "node", "-e", probe], alice_repo, aenv)
    check("run injects the granted variable into the child (and not the PAT)", r.stdout.strip().endswith("INJECTED_OK"), (r.stdout + r.stderr)[-300:])
    check("run propagates the child's exit code", r.returncode == 7, str(r.returncode))
    check("run does not inject the ungranted variable", "UNGRANTED" not in r.stdout)
    after = sorted(p.name for p in alice_repo.iterdir())
    check("run wrote no .env / .env.scaffold file", before == after and ".env" not in after and ".env.scaffold" not in after, str(after))

    # ---------------------------------------------------------------- approve -> pull
    print("\n== approval then env pull ==")
    st, dec, raw = api("POST", f"/projects/{pid}/environment/requests/{req['id']}/decision", {"decision": "approved"}, jwt=owner)
    check("owner approves the request", st == 200, raw[:200])
    r = run_cli("alice pull", ["env", "pull"], alice_repo, aenv)
    check("env pull exits 0", r.returncode == 0, r.stderr[-300:])
    envfile = alice_repo / ".env.scaffold"
    envtext = envfile.read_text(encoding="utf-8") if envfile.exists() else ""
    check("pull wrote .env.scaffold (never .env)", envfile.exists() and not (alice_repo / ".env").exists())
    check("pull wrote the granted value", f"GRANTED_KEY={SENTINEL}" in envtext)
    check("pull included the approved variable", f"UNGRANTED_KEY={SENTINEL_2}" in envtext)
    check("pull stdout/stderr never print values", SENTINEL not in r.stdout + r.stderr and SENTINEL_2 not in r.stdout + r.stderr)
    status_out = subprocess.run([GIT, "status", "--porcelain"], cwd=alice_repo, env=aenv, capture_output=True, text=True).stdout
    check(".env.scaffold is invisible to git", ".env.scaffold" not in status_out)

    # ---------------------------------------------------------------- guard + hook (real commits)
    print("\n== pre-commit guard on the real pulled file ==")
    hook_cmd = f'bun run "{str(CLI).replace(chr(92), "/")}"'
    genv = {**aenv, "SCAFFOLD_HOOK_COMMAND": hook_cmd}
    r = run_cli("alice hooks", ["hooks", "install"], alice_repo, genv)
    check("hooks install exits 0", r.returncode == 0, r.stderr[-300:])
    (alice_repo / "ok.txt").write_text("hello\n")
    subprocess.run([GIT, "add", "ok.txt", ".gitignore", ".scaffold"], cwd=alice_repo, env=aenv)
    ok = subprocess.run([GIT, "commit", "-q", "-m", "ok"], cwd=alice_repo, env=aenv, capture_output=True, text=True)
    check("a clean commit (with the secret-free binding) succeeds", ok.returncode == 0, (ok.stdout + ok.stderr)[-300:])
    (alice_repo / "leak.js").write_text(f'const k = "{SENTINEL}"\n')
    subprocess.run([GIT, "add", "leak.js"], cwd=alice_repo, env=aenv)
    bad = subprocess.run([GIT, "commit", "-q", "-m", "leak"], cwd=alice_repo, env=aenv, capture_output=True, text=True)
    check("a commit containing the pulled secret is BLOCKED", bad.returncode != 0)
    check("blocked-commit output never shows the value or key name", SENTINEL not in bad.stdout + bad.stderr and "GRANTED_KEY" not in bad.stdout + bad.stderr)
    OUTPUTS.append(("blocked commit output", bad.stdout + bad.stderr))
    subprocess.run([GIT, "reset", "-q", "leak.js"], cwd=alice_repo, env=aenv)
    (alice_repo / "leak.js").unlink()

    # ---------------------------------------------------------------- revocation
    print("\n== revocation ==")
    st, grants, _ = api("GET", f"/projects/{pid}/environment/access?environment_variable_id={v1['id']}", jwt=owner)
    gid = next(x["id"] for x in grants if x.get("subject_type") == "group" and x.get("active"))
    st, _, raw = api("DELETE", f"/projects/{pid}/environment/access/{gid}", jwt=owner)
    check("owner revokes the group grant", st == 200, raw[:200])
    r = run_cli("alice run revoked", ["run", "--", "node", "-e", "process.stdout.write(process.env.GRANTED_KEY?'STILL_THERE':'GONE')"], alice_repo, aenv)
    check("after revocation scaffold run no longer injects the variable", r.stdout.strip().endswith("GONE"), r.stdout + r.stderr[-200:])
    r = run_cli("alice status revoked", ["env", "status"], alice_repo, aenv)
    check("status reflects the revocation", re.search(r"GRANTED_KEY\s+not granted", r.stdout) is not None, r.stdout)

    # ---------------------------------------------------------------- rotation (re-grant first)
    print("\n== rotation + lazy re-encryption ==")
    api("POST", f"/projects/{pid}/environment/access/subject/{v1['id']}", {"subject_type": "all"}, jwt=owner)
    st, rot, raw = api("POST", f"/projects/{pid}/environment/rotate-key", {"name": f"e2e-{uuid.uuid4().hex[:6]}"}, jwt=owner)
    check("owner rotates the key", st == 200, raw[:200])
    surface("rotation response", rot)
    r = run_cli("alice run rotated", ["run", "--", "node", "-e", "process.stdout.write(process.env.GRANTED_KEY&&process.env.GRANTED_KEY.startsWith('sk-e2e-sentinel-')?'READABLE':'LOST')"], alice_repo, aenv)
    check("value still readable after rotation", r.stdout.strip().endswith("READABLE"), r.stdout + r.stderr[-200:])

    # ---------------------------------------------------------------- Bob: member, NOT granted
    print("\n== bob: a member with no grant (separate clean machine, file credential store) ==")
    bob_home = TMP / "bob-home"
    benv = clean_env(bob_home, {"SCAFFOLD_CREDENTIAL_STORE": "file"})
    bob_repo = new_repo("bob-repo", benv)
    # Make the only variable ungranted-for-bob: remove the all-grant, leave nothing for bob.
    st, grants, _ = api("GET", f"/projects/{pid}/environment/access?environment_variable_id={v1['id']}", jwt=owner)
    for gr in grants:
        if gr.get("active"):
            api("DELETE", f"/projects/{pid}/environment/access/{gr['id']}", jwt=owner)
    token_b, _ = join_as("bob", bob_jwt, code, bob_repo, benv)
    bcred = bob_home / "config" / "scaffold" / "credentials.json"
    check("file-fallback credential store written for bob", bcred.exists())
    if os.name != "nt" and bcred.exists():
        check("credential file is chmod 600", (bcred.stat().st_mode & 0o777) == 0o600)
    r = run_cli("bob status", ["env", "status"], bob_repo, benv)
    check("bob: status shows nothing granted", "0/2 granted" in r.stdout, r.stdout)
    r = run_cli("bob pull", ["env", "pull"], bob_repo, benv)
    bob_env = (bob_repo / ".env.scaffold").read_text(encoding="utf-8") if (bob_repo / ".env.scaffold").exists() else ""
    check("bob: pull succeeds but writes no secret", r.returncode == 0 and SENTINEL not in bob_env and SENTINEL_2 not in bob_env and "=" not in "".join(l for l in bob_env.splitlines() if not l.startswith("#")))
    st, body, raw = api("POST", f"/projects/{pid}/environment/request", {"key": "GRANTED_KEY"}, token=token_b)
    check("bob: direct retrieval is denied (403)", st == 403, f"{st} {raw[:150]}")
    surface("bob denied retrieval", raw)
    st, body, raw = api("POST", f"/projects/{pid}/environment/pull", {}, token=token_b)
    check("bob: pull API returns no values", st == 200 and body["values"] == [], raw[:200])
    surface("bob pull response", raw)
    r = run_cli("bob run", ["run", "--", "node", "-e", "process.stdout.write(process.env.GRANTED_KEY||process.env.UNGRANTED_KEY?'LEAK':'NONE')"], bob_repo, benv)
    check("bob: scaffold run injects nothing", r.stdout.strip().endswith("NONE"), r.stdout)

    # ---------------------------------------------------------------- sweeps
    print("\n== NON-DISCLOSURE sweep ==")
    st, _, raw = api("GET", f"/projects/{pid}/environment/audit?limit=500", jwt=owner)
    surface("audit trail", raw)
    st, _, raw = api("GET", f"/projects/{pid}/context", jwt=owner)
    surface("GET /context (prompt context)", raw)
    for path in ("members", "tasks", "decisions", "contracts", "environment", "environment/my-access", "environment/groups", "environment/template"):
        st, _, raw = api("GET", f"/projects/{pid}/{path}", jwt=owner)
        surface(f"GET /{path}", raw)
    st, _, raw = api("GET", f"/projects/{pid}/environment/my-access", token=token_b)
    surface("bob /my-access", raw)
    st, _, raw = api("GET", f"/auth/me", token=token_a)
    surface("/auth/me", raw)
    st, _, raw = api("GET", f"/auth/tokens", jwt=alice_jwt)
    surface("/auth/tokens", raw)
    surface("device-start response", http("POST", f"{ENGINE_URL}/auth/cli/device-start", {})[1])
    logf.flush()
    surface("engine log", ENGINE_LOG.read_text(encoding="utf-8", errors="ignore"))
    for name, text in OUTPUTS:
        surface(name, text)
    git_log = subprocess.run([GIT, "log", "-p", "--all"], cwd=alice_repo, env=aenv, capture_output=True, text=True).stdout
    surface("alice git history (all commits)", git_log)
    surface("alice binding file", binding_text)
    dist = ROOT / "dashboard" / "dist"
    if dist.exists():
        surface("dashboard bundle", "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in dist.rglob("*.js")))

    import sqlalchemy as sa
    from app.db.session import _init

    db = _init()()
    try:
        for table in ("events", "decisions", "tasks", "commits", "blockers", "api_contracts", "users", "environment_variables", "environment_requests", "environment_access"):
            col = "project_id"
            try:
                rows = db.execute(sa.text(f"SELECT row_to_json(t)::text FROM {table} t WHERE t.{col} = :p"), {"p": pid}).all()
            except Exception:
                db.rollback()
                continue
            surface(f"DB table {table} (project rows, incl. any embeddings)", "\n".join(r[0] for r in rows))
        # ciphertext must not contain the plaintext either
        rows = db.execute(sa.text(
            "SELECT encode(s.encrypted,'escape') FROM scaffold_secrets.environment_secrets s "
            "JOIN environment_variables v ON v.id = s.environment_variable_id WHERE v.project_id = :p"), {"p": pid}).all()
        surface("secret store ciphertext rows", "\n".join(str(r[0]) for r in rows))
    finally:
        db.close()

    leaked = [(n, SENTINEL in t or SENTINEL_2 in t) for n, t in SURFACES]
    for n, hit in leaked:
        if hit:
            print(f"  LEAK  {n}")
    check(f"neither sentinel appears on any of {len(SURFACES)} swept surfaces", not any(h for _, h in leaked))
    check("neither PAT appears in logs / CLI output / audit / DB",
          not any((token_a in t or token_b in t) for n, t in SURFACES if n in ("engine log", "audit trail") or n.startswith(("CLI", "DB table"))))
finally:
    if engine_proc:
        engine_proc.terminate()
        try:
            engine_proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            engine_proc.kill()
    if pid:
        import sqlalchemy as sa
        from app.db.session import _init

        db = _init()()
        try:
            for stmt in (
                "DELETE FROM scaffold_secrets.environment_secrets WHERE environment_variable_id IN (SELECT id FROM environment_variables WHERE project_id = :p)",
                "DELETE FROM environment_requests WHERE project_id = :p",
                "DELETE FROM environment_access WHERE environment_variable_id IN (SELECT id FROM environment_variables WHERE project_id = :p)",
                "DELETE FROM environment_group_members WHERE group_id IN (SELECT id FROM environment_groups WHERE project_id = :p)",
                "DELETE FROM environment_groups WHERE project_id = :p",
                "DELETE FROM environment_variables WHERE project_id = :p",
                "DELETE FROM invite_redemptions USING invites WHERE invite_redemptions.invite_id = invites.id AND invites.project_id = :p",
                "DELETE FROM invites WHERE project_id = :p",
                "DELETE FROM events WHERE project_id = :p",
                "DELETE FROM users WHERE project_id = :p",
                "DELETE FROM project_members WHERE project_id = :p",
                "DELETE FROM personal_access_tokens WHERE project_id = :p",
                "DELETE FROM projects WHERE id = :p",
            ):
                try:
                    db.execute(sa.text(stmt), {"p": pid})
                    db.commit()
                except Exception:
                    db.rollback()
        finally:
            db.close()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n== RESULT: {len(PASS)} passed, {len(FAIL)} failed ==")
if FAIL:
    print("FAILED:")
    for name in FAIL:
        print(f"  - {name}")
sys.exit(1 if FAIL else 0)
