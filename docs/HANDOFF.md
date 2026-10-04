# HANDOFF

## 2026-10-04 - Prompt 5: one-step onboarding + secure environment transfer (branch `day13-bf-onboarding-env-transfer`; NOT pushed/merged)

**Taken over from an interrupted session.** Already committed on arrival: migration 0008 + `secret_store.py` abstraction (backends, lazy re-encryption, rotation), the engine environment API (grant subjects user/role/group/all, expiry, revoke, request queue, groups, rotate-key, `GET /invites/:code` preview, device-code handshake in `services/cli_auth.py`), plus an UNCOMMITTED, never-run `engine/tests/test_prompt5.py`. Nothing existed for the CLI, local guard, hook, dashboard, TUI or E2E.

**Real engine bugs the first run of that harness exposed (fixed, commit "fix(engine): prompt5 grant resolution"):** `matching_grants` called `.group_id` on UUIDs (500 on any member's `my-access`); naive-vs-aware datetime comparison in grant expiry (500); `rotate_project_key` SQL referenced an unjoined `newk` alias (500); a CLI-minted PAT could not resolve a roster identity (it now acts as the approving human via scope `env:pull`; machine PATs still never create roster rows). Also added `request_status` to `my-access` rows.

**Built this session**
- CLI (fork, `opencode-plugin/opencode/packages/opencode/src/cli/cmd/scaffold-env.ts`): `scaffold join`, `env status|pull|template|request`, `run -- <cmd>` (handled before yargs so the child gets no AGENT/OPENCODE markers and no PAT; exit code/signal preserved; no file written), `hooks install|uninstall|scan`.
- Core (`packages/core/src/scaffold/`): `credstore.ts` (macOS keychain / libsecret / Windows DPAPI / chmod-600 file fallback; `binding.tokenFor` now reads it), `guard.ts` (dotenv parse, matcher, `tool.execute.before` decision, `.gitignore`, hook compose/uninstall, staged scan). Plugin `tool.execute.before` now runs the local guard FIRST, independent of the engine.
- Dashboard: `/cli-auth` (browser leg), `ConnectClient` (shown on Team after creating an invite and on Overview after joining), `EnvAccessAdmin` (grant user/role/group/all + expiry, request queue, groups, key rotation, audit), guided `/projects/:id/setup` wizard (linked from project creation), `JoinPage` accepts full links.
- TUI `/env`: now per-caller `my-access`; selecting a non-granted variable files an access request; owners/admins get Approve/Deny rows.
- Docs: new `docs/ONBOARDING.md`; SCHEMA.md (0008), API_CONTRACTS changelog, AGENTS.md (harness + env var list), `.env.example` files. New env vars: `SCAFFOLD_SECRET_BACKEND`, `SCAFFOLD_DASHBOARD_URL` (engine), `SCAFFOLD_CREDENTIAL_STORE`, `SCAFFOLD_ALLOW_INSECURE_ENGINE`, `SCAFFOLD_HOOK_COMMAND` (CLI).

**Files added:** `engine/tests/test_prompt5_e2e.py`, `opencode-plugin/tests/verify_prompt5.ts`, `dashboard/tests/prompt5.test.tsx`, `docs/ONBOARDING.md`, `scaffold-env.ts`, `credstore.ts`, `guard.ts`, dashboard `CliAuthPage`/`SetupWizardPage`/`ConnectClient`/`EnvAccessAdmin`. Migration 0008 already existed (no new migration; no historical migration touched).

**Tests actually run (all on this Windows machine, live Postgres):** test_prompt5 68/0; **test_prompt5_e2e 66/0** (real uvicorn engine + real `scaffold` CLI via bun, fresh HOME + fresh git repos; invite -> join -> binding -> env status/template/request -> run -> approve -> pull -> hook blocks a real commit -> revoke -> rotate -> non-granted member gets nothing; sentinel swept over 63 surfaces incl. engine log, CLI output, events/DB rows/embeddings columns, ciphertext, git history, dashboard bundle - no leak); test_phase5 91/0; test_auth 135/0; test_phase4 125/0; test_phase3 41/0; test_phase2 46/0; test_day2 31/0; test_day4b 25/0; test_jwks 51/0; test_client_fork 35/0; test_deploy 84 pass / 1 FAIL; verify_plugin 63/0; verify_prompt5 42/0; mcp_sdk_interop 17/0; acceptance_live --self-test 7/0; plugin `npm run typecheck` 0 errors; fork `bun run typecheck` 0 errors; dashboard `npm test` 17/17 (8 new), `npm run build` clean.

**The 1 test_deploy failure is pre-existing and unrelated:** migration 0007 checksum drift against the already-applied DB row (files unmodified in git; same as the Prompt 4 entry). Not "fixed" by rewriting history.

**Status per requirement.** IMPLEMENTED + TESTED: join (loopback handshake incl. wrong-state/foreign-Origin refusal, PAT never printed/stored in repo), Windows DPAPI + file credential stores, env status/pull/template/request, `scaffold run`, grants (user/role/group/all, expiry, revoke), requests approve/deny, audit, rotation + lazy re-encryption, secret-store abstraction (unknown backend fails closed), local guard, pre-commit hook (compose, idempotent, fails closed), dashboard Connect/wizard/admin (vitest), clean-machine E2E.
**IMPLEMENTED, NOT TESTED:** macOS keychain and Linux secret-tool stores (no such hosts here); `join --clone` (needs a real GitHub repo); the TUI `/env` request/approve dialogs (typechecked only - no TTY, same limitation as Prompt 4); the dashboard `/cli-auth` page in a real browser against real Supabase (the E2E harness plays the browser by posting with a minted JWT; vitest covers the page logic with mocked fetch); the actual `tool.execute.before` hook inside a live model session (the decision function + hook are tested; the wiring is typechecked and loaded by `--help`, but not driven by a real model turn).
**PARTIAL / limits:** not a true RFC 8628 device flow (Supabase has none; documented in ONBOARDING.md) - approving browser must be on the same machine as the CLI; `supabase-vault` and `external-kms` are registered drop-in points that fail closed, NOT implemented; the guard knows only values pulled into `.env.scaffold` (run-only users have no local source), exact-match only, bypassable with `--no-verify`; `scaffold run` on Windows runs `.cmd` shims through a shell; `join` opens the browser with PowerShell on Windows.
**Remaining / next person:** drive the TUI `/env` view and a real-browser `scaffold join` once (Supabase-backed); test mac/linux credential stores; set `SCAFFOLD_DASHBOARD_URL` on every deployed engine (join refuses without it); consider moving `cli_auth.py`'s runtime `CREATE TABLE` into a numbered migration.

Nothing pushed, merged or branch-deleted.

---

## 2026-10-04 — Playwright smoke RUN against the live stack (branch `day11-bf-team-dashboard`, commit 9022d10)

The one open verification item from the Phase 6.5 entry is CLOSED. Ran the real browser suite against the live local stack (engine already up on :8000 — /ready green incl. migration 0007; dashboard dev server started detached on :5173 via `npm run dev`, log at dashboard/dashboard-dev.log). Chromium installed via `npx playwright install chromium`. Test user created fresh through the real Supabase Auth signup (email confirmation OFF on this project) and verified engine-side: `GET /auth/me` → 200 with a new account id, 0 memberships.

`E2E_EMAIL=… E2E_PASSWORD=… npx playwright test --project=chromium` → **3 passed (55.2s)**:
1. `auth gate → sign in → create project wizard shows connect instructions` — 8.2s (gate blocks signed-out users; UI sign-in; wizard lands on the connect-your-client step)
2. `deep links + refresh survive on every project route` — 13.2s (API-created project; direct `goto` + `reload` on /projects/:id/overview, /tasks, /team, /environment — all render their markers after BOTH navigation and F5)
3. `invite deep link /join/:code lands inside the returned project` — 8.8s (API-created project + admin invite; `goto /join/<code>` → join → lands on `/projects/<pid>/overview`, refresh holds)

Post-run re-verification: `npm test` 9/9, `npm run build` clean. One real (small) bug the smoke exposed and fixed: the sign-in inputs were placeholder-only with no accessible name (audit item "labels missing" survived on the Login screen because it predates the rewrite) — added `aria-label` to email/password; no other code changes, no feature changes.

Housekeeping: `dashboard/.gitignore` now covers dashboard-dev.log / test-results / playwright-report. The engine on :8000 was NOT started by me (pre-existing); the :5173 dev server WAS started by me and is still running — stop it with `taskkill /PID <pid>` or just close the terminal if restarting later. E2E credentials are passed inline per run (never committed); `dashboard/e2e/probe-user.mjs` creates/verifies the user (sign-in first, signup fallback).

Nothing pushed. Next person: the only remaining unverified leg for this phase is a manual GitHub OAuth round-trip (needs the GitHub provider enabled in Supabase Auth); everything else is now proven live.

---


## 2026-10-04 — Dashboard is now a real team app (branch `day11-bf-team-dashboard` — NOT yet merged/pushed)

The one-page demo is gone. React Router (`/projects`, `/projects/:id/{overview,tasks,team,environment,decisions,contracts,activity,settings}`, `/join/:code`) with a left nav; deep links + F5 work (nginx SPA fallback was already in place). React Query data layer: per-panel loading/error states (one failed request no longer blanks the app), 15s request timeouts with cancel signals, retries that skip 4xx, optimistic task moves with rollback, realtime→invalidation with a 600ms storm-coalescing window. Toasts + a ConfirmDialog replace every `alert()`/`confirm()`. Light/dark theme (CSS variables, `data-theme` on html, localStorage + prefers-color-scheme). Production builds REQUIRE `VITE_ENGINE_URL` — `src/config.ts` throws at boot instead of silently defaulting to localhost (dev still warns + defaults).

**Audit defects fixed:** pasted-UUID landing → real project list from `GET /projects`; create-project wizard (name/goal/deadline/optional GitHub repo) that shows the project ID + the exact connect-your-client env (`SCAFFOLD_ENGINE_URL`, `SCAFFOLD_TOKEN` PAT) and command; `/join/:code` top-level route that HONORS the join response's `project_id` and navigates straight into the project; invite links copyable from the Team page (pending-invites list with redemption trail + revoke, admin-gated); NextActions accept no longer disabled when exactly one task is ready (claims under the signed-in user's `is_me` roster row — acting-as selectors removed everywhere); due-date editing in the task dialog; DONE tasks no longer wrap to TODO (advance button simply absent); task drawer is a real `<dialog>` (native Escape, backdrop, aria); nested interactive controls on cards removed (title button + advance button are siblings); tables in `.table-wrap` (mobile overflow-x); labels/htmlFor/aria-labels added; Environment page auto-loads; PAT management on the projects page (shown-once reveal + revoke).

**Engine changes (all additive, docs updated):** `PATCH .../tasks/:task_id` accepts `due_at` (frozen Day-1 column, previously create-only; same Optional-without-clear semantics as `owner_id`) + new `task_due_changed` event; `POST/GET /projects` carry optional `github_repo` (migration 0007 `migrate_dashboard_team.sql`, `projects.github_repo TEXT NULL`; verified applied live, `migrate --status` clean). No renames, no frozen shape changed, no new env vars.

**Secrets guarantee held:** Environment page renders status words only; values are write-only inputs (type=password, never read back); template download is KEY= lines by engine construction; the dashboard never calls `/environment/request` or `/pull` (agent-runtime transports only).

**Verified this session:** `cd dashboard && npm run build` clean (tsc+vite); new `cd dashboard && npm test` — 9/9 (auth gate sign-out/sign-in/deep-link, create-project wizard → connect instructions, invite join honoring project_id, optimistic task move PATCH, DONE-no-wrap, due-date PATCH, single-ready-task Accept enabled and POSTing `user_id` of the is_me member); prod-build fail-loud probe (empty VITE_ENGINE_URL build contains the throw + no silent localhost); engine harnesses on the live DB: test_phase2 46/46, test_day2 31/31, test_auth 135/135, test_deploy 85/85 (new migration registered), `migrate --status` shows 0007 applied + none pending. Playwright smoke added (config + spec) but NOT executed here — needs `npx playwright install` + a live stack with E2E_EMAIL/E2E_PASSWORD (skips loudly without them, per config).

**Still open / next person:** run the Playwright smoke once against a live engine+Supabase; interactive GitHub OAuth round-trip was not exercised in tests (unit-mocked) — worth one manual pass; bundle is ~593 kB (no code splitting yet — lazy-route the project pages if it matters); the wizard's connect step shows `SCAFFOLD_PROJECT_ID` which the plugin doesn't read yet (plugin uses `SCAFFOLD_DEFAULT_PROJECT_ID` engine-side) — align names in the plugin thread before advertising it. Environment "request" flow is intentionally dashboard-absent (values are runtime-only) — if the owner wants an in-app access-request queue, that's a NEW additive engine route (needs approval).

**Commits on the branch:** 086fc01 (team app shell + engine additive), 14f483c (test suite), plus this docs commit. Do NOT push/merge without the owner.

---

## 2026-10-03 - JWKS verification for Supabase ES256 JWTs
engine/app/services/jwks.py (new cache: kid-selected, TTL 600s, unknown-kid refresh with 30s cooldown, stale-ok 24h, fail closed), auth.py _verify_jwt split into ES256/RS256 (JWKS) vs HS256 (SUPABASE_JWT_SECRET, legacy) paths with alg pinned per path. SUPABASE_URL is now the only required var for asymmetric projects. New harness: python -m tests.test_jwks (51). NOT verified: a real browser login.
## 2026-10-03 - Final verification pass: dashboard auth UI (branch `day10-final-dashboard-auth`)

**Finding:** the Phase 6 backend was real, but the dashboard was never integrated - it still had
the pre-auth "Paste a project ID to join" form, sent NO `Authorization` header (every engine call
returned 401, visible in the engine logs), and used an "Acting as" dropdown for identity. The
Phase 6 notes had explicitly deferred it ("dashboard UI thread is separate").

**Built:** `lib/supabase.ts` (shared Supabase client, session JWT), `lib/api.ts` (Bearer on every
call, `ApiError`, 401 -> sign-in handler, `/auth/me`, `/projects`, create project, PAT calls),
`components/Login.tsx` (email+password, sign-up, GitHub OAuth, clear "not configured" error),
`components/ProjectPicker.tsx` (GET /projects list, create, join-with-invite-code, PAT mint/revoke),
`App.tsx` (session gate, Sign out, role badge, Projects back-button), realtime now uses the signed-in
client (RLS-scoped). "Acting as" removed from Team/Environment; NextActions defaults to the caller's
own roster row. Engine: `GET /projects/:id/members` gains additive `is_me` (no account ids exposed).
Compose: dashboard build args come from repo-root `.env` (new `.env.example`); `dashboard/.env` is NOT
visible to the Docker build.

**Needs the human:** add `SUPABASE_JWT_SECRET` to `engine/.env` (absent today -> every JWT call 503s)
and confirm `VITE_SUPABASE_*` in repo-root `.env`; rebuild with `docker compose up -d --build`.
Existing project rows created before Phase 6 have no membership for your account: set
`SCAFFOLD_BOOTSTRAP_ACCOUNT_IDS=<your supabase user id>` ONCE (dev only) so you are promoted to owner,
or create a new project from the picker.

**Not verified:** an interactive sign-in against the real Supabase project (needs the JWT secret + a
real user). Verified instead: headless Edge renders the sign-in screen from the Docker image; engine
401/503 behaviour; full harness suite 696/696.
## Current State — 2026-10-03 — Buffy (Day 9 DEPLOY HARDENING on branch `day9-bf-deploy-hardening` — NOT yet merged/pushed)

**Goal:** make the engine deployable so teammates on different PCs share ONE engine (not
localhost:8000). Deliverables, all on the branch and uncommitted at time of writing
(committed in small pieces this session; nothing pushed):

- **Container + one-command deploy** — `engine/Dockerfile` (python:3.12-slim, non-root
  UID 1001, `/health` HEALTHCHECK, uvicorn without access log/server header),
  `dashboard/Dockerfile` (node build → nginx-unprivileged), root `docker-compose.yml`
  (engine :8000 + dashboard :8080, optional `local-db` profile = pgvector/pgvector:pg16
  on :5433), `engine/fly.toml` (production env, TRUST_PROXY=1, `/health` check,
  min 1 machine), `dashboard/fly.toml` + `nginx.conf`. `docker compose config` validates.
- **Migration runner** — new `engine/app/db/migrations.py`: ordered manifest of the six
  existing SQL files, recorded in a new `schema_migrations` bookkeeping table (version,
  name, checksum, applied_at, execution_ms, skipped_statements). `python -m
  app.scripts.migrate [--status|--check|--strict|--retry-skipped]` and from-zero
  `python -m app.scripts.bootstrap_db [--lenient|--status]` (pgcrypto + vector extensions
  with Supabase fix hints, migrations, Realtime publication repair, keyring verification).
  `schema.sql` made fully idempotent (`IF NOT EXISTS`) so adopting an existing DB replays
  as a no-op. Startup applies pending migrations fail-open; `/ready` reports pending.
- **Config + safety** — central `validate_settings()` (dev = loud warnings, `SCAFFOLD_ENV=
  production` = fatal with actionable messages); structured JSON logging with secret
  redaction (PATs/Bearer/JWT/`password=`/DSN passwords; bodies+headers never logged);
  `X-Request-Id` middleware + one access log line per request; deterministic in-process
  rate limiting on auth/reason/secret scopes (429 + Retry-After + X-RateLimit-*);
  tightened CORS expose-headers; new `GET /ready` readiness probe (DB + migrations, 503
  until good — `/health` unchanged).
- **Docs** — new `docs/DEPLOYMENT.md` (Fly.io recommended + Railway notes, full env table,
  bootstrap, custom domain, GitHub webhook with the deployed URL) and `docs/OPERATIONS.md`
  (backup/restore with a restore drill, secret-key rotation runbook, rate-limit caveats,
  migration rules, incident runbook). AGENTS.md / SCHEMA.md / API_CONTRACTS.md updated
  (additive only); all Day-9 env vars in `engine/.env.example`.

**Bug found and fixed during from-zero verification:** two invites for the same project
created in the same SECOND with the same TTL produced the SAME code
(`project_id.expiry.signature` is content-defined), and a revoked row still occupies that
code on `UNIQUE(code)` — the second `POST .../invite` 500'd. Supabase's network latency
hid this; the fast local rig exposed it. The route now allocates a unique expiry until the
code is free (tested same-second create + revoke-then-create, both green). Also removed the
stray committed `webhook-test.txt`.

**Verified on hardware this session:** from-zero on a throwaway Postgres 17.11 + pgvector
0.8.1 rig (user-space, no admin — Docker Desktop cannot start on this machine: no
WSL/hypervisor, `com.docker.service` Stopped, so the IMAGE BUILD COULD NOT BE RUN HERE —
this is the one deliverable verified by config + rig rather than a container; `docker
compose config` validates clean). `bootstrap_db --lenient` applied all 6 migrations from
zero (only Supabase-only RLS/role statements skipped, by design), a second run reported
`migrations already applied`, `migrate --status` shows no pending / no checksum drift.
Full engine sweep green: **test_day2 31, test_day3 42, test_day4b 25, test_day5 76,
test_phase2 46, test_phase3 41, test_phase4 125, test_phase5 91, test_auth 116** (+1
legitimate Supabase-only RLS skip on plain PG), new **test_deploy 84/84**. Migration runner
also applied cleanly to the live Supabase project earlier (all 6, 0 skips after
`--retry-skipped`).

**Next person should:** run `python -m app.scripts.bootstrap_db` against a fresh Supabase
project, set the Fly secrets from `docs/DEPLOYMENT.md` §1, `fly deploy`, confirm `/ready`
returns 200, then do the two-laptop pass (dashboard + plugin pointed at the deployed URL).
If Docker Desktop gets fixed, run `docker compose up -d` and the image build once to close
the one unverified deliverable.

---
## Current State — 2026-10-03 — Buffy (Phase 6 REAL AUTHENTICATION MERGED to `main` via PR #13)

Phase 6 (real authentication) landed on `main` via [PR #13](https://github.com/themdmohsin/Scaffold/pull/13)
(branch `day8-bf-real-auth`, merge commit 9dfc4b2 — a clean 6-commit line off `00e88d1`, no conflicts).
Post-merge re-verification on `main`: `python -m tests.test_auth` **133/133**, `python -m tests.test_day2`
**31/31**. The detailed entry below (written pre-merge on the branch) describes exactly what is now on
main — no follow-up merge work was needed.

---
## Current State — 2026-10-03 — Buffy (Phase 6 REAL AUTHENTICATION on branch `day8-bf-real-auth` — NOT yet merged/pushed)

The placeholder identity model is GONE. There is no "acting as" dropdown data path left in the
engine: every route and every MCP tool requires `Authorization: Bearer`, identity comes only from
that credential, and the legacy `requesting_user_id` / `user_id` / invite `name` / `granted_by`
fields are accepted-but-ignored so old clients degrade instead of forging. Two credential kinds:
Supabase Auth JWTs (humans; HS256 via `SUPABASE_JWT_SECRET`, `aud=authenticated`,
`iss=<SUPABASE_URL>/auth/v1`, exp+sub required) and `scaffold_…` personal access tokens (plugin/
CLI/MCP; SHA-256 hash stored, raw shown once, revocable, optional project scope). Accounts mirror
Supabase `auth.users`; `project_members` carries owner/admin/member roles enforced everywhere;
`users.account_id` links the frozen roster to the account (human row + its agent rows).
Unchanged legacy repo table/route names — everything is additive per the freeze rule.

Status codes: 401 no/invalid/revoked credential; 403 valid but not an active member / role too
low; 503 when `SUPABASE_JWT_SECRET` is unset — the engine fails CLOSED, never trusts. `/mcp` is
Bearer-gated at the ASGI layer before any tool code runs. Role semantics: member = read + tasks/
decisions/contracts/agents + MCP reads + granted env values; admin = + member management +
invite create/list/revoke; owner = + env mutations/grants/rotation + ownership. Exactly one
active owner per project (services/auth.py `_promote_to_owner`). Invites are now REAL rows
(single/multi-use, expiry, role, revocable) with an `invite_redemptions` trail — the Day-5 HMAC
code format is preserved so old links still work (join mints a governed row for a legacy code),
and join is JWT-only (PATs 403). Supabase RLS (SELECT-only `member_read` policies via a
SECURITY DEFINER `scaffold_is_active_member`, plus per-account self-read) now covers EVERY
public table for the anon key + Realtime; the engine keeps the service key and bypasses RLS.
CORS is configured from `SCAFFOLD_CORS_ORIGINS` (empty = wildcard, dev-only).

New routes (all additive; full shapes in `docs/API_CONTRACTS.md` → "Authentication & authorization"):
`GET /auth/me` (verified identity + memberships), `POST /auth/tokens` (raw token exactly once),
`GET /auth/tokens`, `DELETE /auth/tokens/:token_id`, `GET /projects` (my projects + role),
`GET /projects/:id/invites` (admin; includes redemption trail), `DELETE /projects/:id/invites/:id`.
`POST /projects` now makes the CALLER the owner (roster row + `owner_user_id`);
`POST /projects/:id/invite` gained additive `supabase_role`/`max_uses`/`ttl_seconds` knobs.

**New env vars**: `SUPABASE_JWT_SECRET` (engine, REQUIRED — else 503 fail-closed),
`SCAFFOLD_CORS_ORIGINS` (engine), `SCAFFOLD_BOOTSTRAP_ACCOUNT_IDS` (engine, DEV/SEED ONLY —
auto-promotes listed Supabase user ids to owner on projects they touch), `SCAFFOLD_TOKEN`
(plugin — the PAT sent as Bearer; also injected into shell.env). All in `engine/.env.example` /
`opencode-plugin/README.md`; the frozen env list in AGENTS.md was extended, nothing renamed.

**Verified on hardware this session** (live Supabase DB): new `python -m tests.test_auth`
**133/133** — credential primitives, 401 sweep (15 read + 13 write routes), 403 non-member sweep,
role gates, env grant/revoke with value non-disclosure, member removal takes effect immediately,
ownership-to-removed-member refused, PAT mint/use/scope/revoke (raw never stored), invite
lifecycle (cap/expiry/revocation/redemption attribution), cross-project isolation, 503 fail-closed
then recovery, and live RLS probes as the `anon` role with forged `request.jwt.claims` (member
sees own project + own account only; outsider sees zero rows; ciphertext schema invisible).
Full engine sweep green: test_day2 31, test_day3 42, test_day4b 25, test_day5 76, test_phase2 46,
test_phase3 41, test_phase4 125, test_phase5 91. Migration `migrate_auth.sql` applies 65/65 with
ZERO skips (the two earlier skips were fixed: `environment_access` policy now scopes through its
variable, invites publication is exception-wrapped). Plugin: `node tests/verify_plugin.ts`
**63/63** (every MCP call carries the PAT, incl. after outage recovery), `npm run typecheck`
**CLEAN** (the PRE-EXISTING vendored-SDK `Headers.entries` error is fixed by adding
DOM.Iterable to the plugin tsconfig), `python tests/mcp_sdk_interop.py` 17/17,
`python tests/acceptance_live.py --self-test` 4/4 (the live leg now refuses to run without a
PAT). `cd dashboard && npm run build` clean (UI intentionally unchanged — separate thread).
Commits on the branch: 7461702 (auth foundation), 0c67837 (routes + MCP gate), 92c67a6 (tests),
3aab18e (plugin), plus this docs commit.

What's still broken / not done: the dashboard has NO auth UI yet (next thread — "What the
dashboard needs" in API_CONTRACTS.md lists exact calls: Supabase sign-in, send the JWT to the
engine, `GET /auth/me` for memberships/roles, replace the acting-as dropdown with the session);
`personal_access_tokens.scopes` is reserved and NOT enforced (project pinning is the only extra
restriction); RLS enforcement probes skip loudly on plain-Postgres rigs (no auth.uid()/anon
role) where the engine's own require_member checks still hold; the live plugin acceptance run
(`SCAFFOLD_TOKEN=scaffold_... python tests/acceptance_live.py`) against a running engine was NOT
executed this session — it needs the engine + Postgres up and a freshly minted PAT;
`SCAFFOLD_BOOTSTRAP_ACCOUNT_IDS` must be EMPTY in any real deployment.

Next person should: set `SUPABASE_JWT_SECRET` in engine/.env (Supabase → Settings → API → JWT
Secret), start the engine (migration auto-applies), sign in via Supabase Auth to get a JWT or
mint a PAT with `POST /auth/tokens`, then `SCAFFOLD_TOKEN=scaffold_... python
opencode-plugin/tests/acceptance_live.py` against the live engine to see the authenticated block
an agent receives; then build the dashboard auth UI per API_CONTRACTS.md. Do NOT push/merge the
branch without the owner.

---
## Current State — 2026-10-01 — Buffy (Phase 5 Secure Environment & Context COMPLETE on branch `feature/secure-environment`)

The project can now answer "what configuration does this project require?" — and hand the RIGHT
secret to the RIGHT agent/developer at runtime — without ever displaying or logging a value.
Three strictly separated layers: metadata (`environment_variables`), permissions
(`environment_access`), values (`scaffold_secrets.*`, non-public schema, pgcrypto AES-256,
key generated server-side inside Postgres). Status (Configured / Required · Missing / Optional ·
Not configured) is computed from a boolean, never a value. `GET /context` gains NOTHING env-
related, so values can never reach embeddings, prompts, or `get_project_context()`. The plugin
is UNCHANGED by design: values flow MCP → agent runtime directly, never through the plugin or
the dashboard. Owner-gated mutations reuse the Phase 3 placeholder `requesting_user_id` model;
retrieval requires active membership + a per-variable grant (no blanket member access).
Supabase Vault was evaluated first and rejected on this DB (its AEAD internals need superuser;
pgcrypto PGP works with the service role) — limitation honestly documented in SCHEMA.md.

**Verified on hardware this session**: `python -m tests.test_phase5` **89/89** (pure units + DB-
backed route legs incl. the non-disclosure sweeps over events/context/tasks/members + MCP over
the real wire at 127.0.0.1:8907: authorized agent gets the value, second agent gets a structured
`authorized:false` denial, ciphertext never contains plaintext, keyring never contains values),
full regression green — test_day2 31, test_day3 35, test_day4b 25, test_day5 74, test_phase2 43,
test_phase3 40, test_phase4 125 — **373 passed, 0 failed** across all seven suites;
`cd dashboard && npm run build` clean (tsc + vite); `cd opencode-plugin && node
tests/verify_plugin.ts` 55/55 (plugin untouched). `npm run typecheck` has one PRE-EXISTING error
in the vendored OpenCode SDK (`opencode/packages/sdk/js/src/gen/client/utils.gen.ts` `Headers.entries`,
Node lib target) — not introduced by Phase 5, does not affect the functional gate.

What's new (all additive; every frozen route/MCP tool/event untouched):
- `engine/app/db/migrate_phase5.sql` — idempotent DDL (verified 3× on the live Supabase DB,
  incl. a bytea→text keyring repair step for earlier revisions): `public.environment_variables`
  (key-shape CHECK `^[A-Z][A-Z0-9_]*$`, UNIQUE(project_id,key)), `public.environment_access`
  (UNIQUE(environment_variable_id,user_id)), 4 indexes, realtime publication for both public
  tables, then `scaffold_secrets.keyring` (32-byte key as hex TEXT via `encode(gen_random_bytes(32),'hex')`)
  + `scaffold_secrets.environment_secrets` (ciphertext FK-cascaded; no orphan rows), REVOKE ALL
  from anon/authenticated (exception-tolerant DO blocks — roles may not exist off Supabase).
- `engine/app/services/secret_store.py` — the ONLY module touching values. Encrypt/decrypt run
  SERVER-SIDE in single statements (`pgp_sym_encrypt(..., 'cipher-algo=aes256')` / `pgp_sym_decrypt`);
  the plaintext is a bind parameter + the ciphertext column, nothing else; the wrapping key is
  resolved by an in-statement subquery and never selected into Python. Fail-closed:
  `SecretStoreUnavailable` on a missing keyring (never a plaintext fallback).
- `engine/app/services/environment.py` — deterministic L1/L2 logic: key validation
  (SCREAMING_SNAKE_CASE), status words (configured / required_missing / optional_missing),
  membership (`require_member` — active member of THIS project) + owner gates, grants, the
  request flow (grant check precedes the configured check so configuration status never leaks
  to non-granted users), env pull (granted-only, missing grants omitted silently), template
  (KEY= lines only), audit readers. Ten new `env_*` event types — payloads value-free by
  construction (values are not in scope in this module).
- `engine/app/routes/environment.py` — 12 routes under `/projects/{id}/environment`: GET status
  (both `/environment` and `/environment/`), POST/PATCH/DELETE variables (PATCH + value_changed
  = rotation; permissions/metadata untouched), POST/GET/DELETE access, POST request, POST pull
  (`.env.scaffold` body + never-commit warnings — the `scaffold env pull` transport), GET
  template, GET audit.
- MCP (additive; frozen eight untouched): `get_project_environment` (metadata + configured
  booleans), `get_environment_template` (value-free), `request_environment_value(key, user_id?,
  project_id?)` — the runtime carrier: `{authorized:true, key, value}` only for granted
  members/agents, structured `{authorized:false, reason}` denial otherwise (NOT an error);
  omitted `user_id` resolves only when exactly one active agent exists.
- Dashboard: new `components/Environment.tsx` — status table with the three display words,
  acting-as selector, define/rotate (password input — type-only, never read back)/remove,
  per-variable grants view + grant/revoke, template viewer. NO code path renders a stored value.
  `lib/api.ts` gained additive types + calls; CSS appended to `index.css`; one panel mount in
  `App.tsx`.
- New OPTIONAL env var: `SCAFFOLD_SECRET_KEYRING` (engine) — pins the active keyring row NAME;
  the key material itself is always generated inside Postgres and never lives in an env file.
  Added to `engine/.env.example`.

CLI/OpenCode story: no separate CLI tool was built (repo rule — no new tool ecosystem). The
`scaffold env pull` / `env status` / `env template` workflow rides the existing surfaces: the
plugin already speaks MCP (`request_environment_value` = runtime injection for agents), and
`POST /environment/pull` + `GET /environment/template` are the transport for a future thin CLI
wrapper or curl-driven pull. `.env.scaffold` (never `.env`) is the generated file, with a
review-before-use + never-commit header.

Known limitations: DB-resident key = same trust tier as Vault's default — anyone who can query
BOTH `keyring` AND `environment_secrets` as the service role can decrypt (KMS upgrade = swap the
two functions in `secret_store.py` only); no real auth anywhere in the repo yet (the placeholder
`requesting_user_id`/`user_id` trust model — values are only as protected as network access to
the engine); grants are per (variable, user) — role/group-based grants and expiry are future
work; no key-rotation RUNBOOK yet (the schema records each ciphertext row's `key_id`, so lazy
re-encryption is possible, but no endpoint re-encrypts old rows).

Next person should: re-run all eight suites on their machine (`python -m tests.test_phase5` is
the new one; the migration auto-applies at engine startup, idempotent), open the dashboard →
Environment panel, define DATABASE_URL with an initial value, grant it to a second member, and
verify the status shows Configured with no value anywhere — then try `POST /environment/request`
as the granted member (value comes back) and as the non-granted member (403 + a
`env_secret_access_denied` audit event).

---
## Current State — 2026-09-30 — Buffy (Phase 4 Intelligent Coordination MERGED to `main` via PR #12)

Phase 4 (intelligent coordination) landed on `main` via [PR #12](https://github.com/themdmohsin/Scaffold/pull/12)
(branch `feature/intelligent-coordination`, commit df12cfa, merge 418e10a). Post-merge re-verification on
`main`: `python -m tests.test_phase4` **125/125**, `cd dashboard && npm run build` clean. The detailed entry
below (written pre-merge on the branch) describes exactly what is now on main — no follow-up merge work
was needed: the branch was a single clean commit off 469d29b and applied without conflicts.

The COORDINATE layer now answers "what should I work on?" and "what should happen next in this
project?" — deterministic first, AI only to explain (fail-open; no LLM call unless `explain=true`).
All additive on top of Phases 1-3; every frozen route/MCP tool/event untouched.
**Verified on hardware this session**: `python -m tests.test_phase4` **125/125** (pure units + DB-backed
route legs over the live Supabase DB, incl. both new MCP tools over the real wire), full regression
green — test_day2 31, test_day3 35, test_day4b 25, test_day5 74, test_phase2 43, test_phase3 40 —
**373 passed, 0 failed** across all seven suites; `cd dashboard && npm run build` clean (tsc + vite).

What's new (NO schema changes — pure computation over existing tables; nothing new stored except
two event types):
- `engine/app/services/coordination.py` — pure deterministic intelligence (repo rule #3): state
  classification READY / BLOCKED / WAITING_ON_DEPENDENCY / IN_PROGRESS / REVIEW / DONE over the
  existing `tasks`+`task_dependencies`+`blockers` graph; explainable scoring (priority 40/30/20/10,
  assignment +25, downstream +4/cap 20, deadline +10/+5, age +2 — every factor echoed as reasons);
  "what should I work on?" pipeline (own ready → continue in_progress → the dependency that
  unblocks own blocked work → claimable unassigned → honest note); project next action
  (resolve_conflict > review_task > unblock_task > start_task > all_clear); duplicate/overlap
  detection (conservative token-Jaccard over open tasks, surfaces "potential overlap", mutates
  nothing); contract collisions (two open tasks registered the same method+route via
  `api_contracts.created_by_task_id` — grounded, never filename-guessed); cross-owner dependency
  awareness ("Alice is waiting on Bob"); rejection memory honored from events (7-day window).
  `coordination_data.py` = bounded plain-row loaders (routes/team.py pattern).
- Routes (`app/routes/coordination.py`, all additive): `GET /projects/:id/tasks/ready`,
  `GET /projects/:id/recommendations?user_id=`, `GET|POST /projects/:id/recommendations/next`,
  `GET /projects/:id/coordination`, and the human-override pair
  `POST /projects/:id/tasks/:task_id/accept-recommendation` (201 assigns via the frozen
  `tasks.owner_id` path + `recommendation_accepted`/`task_assigned` events; idempotent re-accept
  200) / `.../reject-recommendation` (200, `recommendation_rejected` event → hidden from that
  member's suggestions for 7 days; no other mutation). Membership is validated against the
  project roster (`user_id` of another project → 400) under the repo's existing no-auth trust model.
- MCP (additive; frozen six untouched): `get_ready_tasks()`, `get_recommended_task(user_id?, project_id?)`
  — both deterministic, same pure service as the HTTP routes.
- AI usage: one new helper `reasoning.explain_recommendation(title, reasons)` — the LLM only
  phrases already-decided facts into one sentence, receives nothing else, returns None on any
  trouble (reasoning.py stays the only LLM file). Dashboard loads never call it.
- Dashboard: new `components/NextActions.tsx` — recommended next step (color-coded by kind) with
  **Accept & claim / Not now** override buttons + "acting as" member picker, READY TO START /
  BLOCKED / NEEDS REVIEW / CONFLICTS columns ("Potential overlap detected" rows included),
  who-is-doing-what footer; one deterministic GET per load (`fetchCoordination`, degrades to a
  hidden panel against older engines); CSS appended to `index.css`; `lib/api.ts` gained additive
  types + calls only.
- No new env vars; no secrets touched.

Demo recipe: project with 2 members + 1 agent → tasks in every state (done / in_progress / review /
blocked / waiting-on-dep / ready) → `GET /tasks/ready` shows only the ready one with reasons →
`GET /recommendations?user_id=<agent>` gives the agent its own recommendation → complete the
blocking dependency → the waiting task flips to READY (dependency-aware) → accept → task assigned
to the acceptor; reject → gone from their suggestions → register two contracts with the same
route from two different tasks → project next action becomes `resolve_conflict` with reasons.

Known limitations: ready/recommendation reads are per-request computed (no cache — fine at demo
scale; add a short TTL cache if boards grow); overlap detection is lexical only (embeddings-based
similarity would need an `embedding` column on tasks — deliberately not added to keep Phase 4
schema-free); `explain=true` is the only LLM touchpoint and fails open; no real auth anywhere
(same trust model as every other route — `user_id` is roster-validated, not session-verified).

Next person should: run the seven suites once on their machine, then drive the demo recipe against
two browser tabs (acting-as Alice vs the agent) — the coordination panel updates on refetch.

---
## Current State — 2026-09-30 — Merge (Phase 2 + Phase 3 reconciled onto `main`)

Phase 3 (team collaboration) merged to `main` first via PR #9. Phase 2 (Project Control Center) was then committed on `feature/project-control-center` and merged into it locally to reconcile against the new `main`. Six conflicts, all in shared files the two phases both touched (`App.tsx`, `docs/API_CONTRACTS.md`, `docs/HANDOFF.md`, `docs/SCHEMA.md`, `engine/app/db/session.py`, `engine/app/main.py`) — every one was additive-vs-additive (new import next to new import, new router next to new router, new changelog line next to new changelog line), no logic overwritten on either side. `App.tsx` had one extra wrinkle: both phases had independently extracted the same inline refresh logic into an identical `refresh()` helper — the duplicate was removed, one kept. `session.py`: adopted Phase 2's cleaner shared `_apply_sql_migration(engine, filename, label)` helper for all three migrations (day3/phase2/phase3), dropping Phase 3's now-redundant `_phase3_migration_applied` guard (the outer `_init()` memoization already prevents re-runs). `main.py`: both new routers (`users` from Phase 2, `team` from Phase 3) are complementary, not overlapping — kept both. Re-verified after resolution: `test_day2` 31/31, `test_day3` 35/35, `test_day4b` 25/25, `test_day5` 74/74, `test_phase2` 43/43, `test_phase3` 40/40 — **248/248 passed**; `npm run build` clean.

---
## Current State — 2026-09-30 — Buffy (Developer A, Phase 2 Project Control Center COMPLETE on branch `feature/project-control-center`, uncommitted)

The COORDINATE layer's task board is built end-to-end on this branch (DB → API → UI → tests), docs
changelog entries included. **Verified on hardware this session**: `python -m tests.test_phase2`
43/43 (incl. migration idempotency + teardown), regressions green — test_day2 31, test_day3 35,
test_day4b 25, test_day5 74 — and `cd dashboard && npm run build` clean (tsc + vite).

What's new (all ADDITIVE; frozen routes/shapes byte-identical, pinned by test_phase2):
- DB (`engine/app/db/migrate_phase2.sql`, auto-applied at startup after migrate_day3.sql): tasks gains
  `description/priority/blocked/created_by/completed_at` + status CHECK widened with `'review'`;
  blockers + task_dependencies join the supabase_realtime publication.
- API: tasks GET/POST/PATCH gain additive fields (`dependencies`, `blocked_by_dependencies`,
  `is_blocked`, priority, blocked, …); new `POST/DELETE /projects/:id/tasks/:task_id/dependencies`,
  `GET /projects/:id/users` (read-only roster); `GET /context` gains `task_counts` (incl. review/blocked)
  and `open_conflicts` (blockers with task_id NULL). Manual blocked ⇄ blockers row is upsert/resolve
  with dedupe. New events: task_status_changed/completed/assigned/priority_changed/blocked/unblocked/
  dependency_added/dependency_removed (next to the frozen task_created/task_updated).
- Dashboard: Overview strip (health + counts + progress), 4-column TaskBoard (TODO/IN PROGRESS/REVIEW/
  DONE) with create + advance, TaskDetail drawer (edit/assign/priority/block+reason/dependencies),
  ActiveWork, BlockersPanel (task blockers vs contract conflicts), ActivityFeed, realtime now covers
  blockers + task_dependencies. New files: components/{Overview,TaskBoard,TaskDetail,ActiveWork,
  BlockersPanel,ActivityFeed}.tsx, lib/format.ts; modified: App.tsx, lib/api.ts, lib/realtime.ts, index.css.
- No new env vars; no secrets touched.

Known limitations: no cross-project task scoping UI beyond URL project_id (API enforces scoping);
dependency cycles are not rejected server-side (display-only impact, is_blocked computed per edge);
ActiveWork derives "who's working" from tasks+events (agent-session identity is Phase 3). Uncommitted —
suggest commit message: `feat: phase 2 project control center — task board, dependencies, blockers,
activity, users roster, realtime + tests`.

Next person should start with: `git status` on this branch (13 modified + 8 new files awaiting commit),
run the suites above once on their machine, then pick up Phase 3 (identity/agent sessions) — ActiveWork
was shaped to extend without rewriting.

---

## Current State — 2026-09-30 — Developer B (Phase 3 team collaboration COMPLETE on branch `feature/team-collaboration`, built from `main` @ 9511e5e, uncommitted-at-write-time)

Built independently from `main` (NOT from the uncommitted Phase 2 `feature/project-control-center` branch — Phase 2 hadn't merged, per the Phase 3 brief's "build against stable pre-Phase-2 architecture" instruction) in a separate git worktree (`../Scaffold-team-collab`) so Developer A's uncommitted work was never touched.

What's new (all ADDITIVE; every existing route/shape byte-identical, pinned by test_phase3 + the full regression re-run):
- DB (`engine/app/db/migrate_phase3.sql`, auto-applied at startup after migrate_day3.sql, same idempotent pattern): `users` gains `kind` ('developer'|'agent', default 'developer'), `agent_provider`, `agent_model`, `agent_session_id`, `membership_status` ('active'|'removed'), `joined_at`; `projects` gains `owner_user_id` (FK → users, ON DELETE SET NULL so cleanup never deadlocks on it). Two new indexes; `users` joins the `supabase_realtime` publication. No renames, no new tables — agents and developers share the one `users` roster (repo rule: no duplicate systems); Day 5's stateless invite/join is untouched (still no invites table).
- API: `GET /projects/:id/members` (roster + a computed, non-stored `activity_status`: ACTIVE/IDLE/BLOCKED/OFFLINE, derived from real tasks/decisions/events recency — never faked presence, never an LLM call, see `engine/app/services/team.py`), `PATCH /projects/:id/members/:member_id` (role/kind), `DELETE /projects/:id/members/:member_id` (soft-remove), `POST /projects/:id/agents` (upsert an AI agent as a first-class `users` row — provider/model are free text, nothing vendor-specific hardcoded), `POST /projects/:id/owner` (bootstrap/transfer ownership). Task assignment reuses the existing frozen `tasks.owner_id` + `PATCH /projects/:id/tasks/:task_id` unchanged — no second task/assignment system. `GET /projects/:id/context` gains one additive key: `project.owner_user_id`. New events (existing `events` table, no second activity log): `member_role_changed`, `member_removed`, `agent_registered`, `agent_session_updated`, `project_owner_set`.
- Auth model: this repo has zero authentication anywhere (confirmed by inspection before writing any code — no Supabase Auth wiring, no JWT, no bearer headers on any existing route). Per the brief ("smallest architecture compatible with existing system and future auth", "don't overengineer"), owner-gated mutations (`PATCH`/`DELETE members`, ownership transfer) accept a plain `requesting_user_id` compared server-side to `projects.owner_user_id` — a placeholder authorization hook, not verified identity. Open (no gate) until a project has an owner, matching every other route's current trust model. Becomes a real session identity once Supabase Auth (or similar) is wired in — that's the integration point for whoever adds auth next.
- Dashboard: new isolated `components/Team.tsx` (roster table with role/kind/current-task/activity-status/last-activity columns, "acting as" dropdown standing in for a logged-in identity, invite-link generator, join-with-code mini-form, agent-registration mini-form, make-owner/change-role/remove row actions) + matching CSS appended to the end of `index.css` (pure append, to minimize merge overlap). `App.tsx` touched minimally: one new import, one new field on `ProjectData`, one new `Promise.all` entry (`fetchMembers`, wrapped in `.catch(() => [])` so an older engine without this route degrades to an empty roster instead of failing the whole project load), one new `refresh()` helper (previously inline), one `<Team>` mount. `lib/api.ts` gained new exports only (`MemberInfo`, `InviteInfo`, `fetchMembers`, `createInvite`, `joinProject`, `registerAgent`, `updateMember`, `removeMember`, `setProjectOwner`) — nothing existing renamed or removed.
- Tests: `engine/tests/test_phase3.py` (40 checks — pure `services/team.py` units offline, DB-backed route legs for members/agents/ownership/removal, same skip-loudly-without-DATABASE_URL pattern as test_day5). Full regression re-run clean on the real Supabase DB: test_day2 31/31, test_day3 35/35, test_day4b 25/25, test_day5 74/74, test_phase3 40/40 — **205 passed, 0 failed**. `cd dashboard && npm run build` clean (tsc -b && vite build).
- Docs: `docs/SCHEMA.md` (new users/projects columns + indexes, changelog entry), `docs/API_CONTRACTS.md` (new "Team collaboration routes" section + changelog entry — this also retroactively documents Day 5's `/invite` and `/join`, which existed but were never listed as routes). No new env vars; `.env.example` untouched.

Known limitations / next steps: `requesting_user_id` is not verified (see auth model above) — the first thing a real auth integration should do is make the engine derive it from a session instead of trusting the request body. `activity_status` is activity-derived, not live presence (no heartbeat/websocket exists) — thresholds (15min=ACTIVE, 24h=IDLE cutoff) are in `services/team.py`, easy to retune. The Team panel's "acting as" selector is a demo affordance, not a login. This branch was built from `main` (9511e5e), not from Developer A's uncommitted Phase 2 work on `feature/project-control-center` — when Phase 2 merges, `App.tsx`/`lib/api.ts`/`index.css` will need a manual integration pass (both branches touch these three files; Team's additions are isolated blocks that should merge cleanly, but expect conflict markers, not silent data loss).

Next person should: merge Phase 2 first (it's further along / already reviewed per its own HANDOFF entry), then rebase/reapply this Phase 3 diff on top and resolve the three shared-file conflicts (`App.tsx`, `lib/api.ts`, `index.css`) — everything else in this diff (new files: `migrate_phase3.sql`, `services/team.py`, `routes/team.py`, `components/Team.tsx`, `tests/test_phase3.py`) applies with zero conflict risk. Suggested commit message below.

*(Reconciled 2026-09-30 — see the merge entry at the top of this file: Phase 3 landed on `main` first via PR #9, Phase 2 was merged into it afterward, six shared-file conflicts resolved, 213/213 re-verified.)*

---

## Current State — 2026-09-28 — OpenCode (PR #6 merged; the last unproven leg PASSED — and it uncovered a real bug; model fallback chain; demo project reset to pristine)

Worked the day6/7 leftover list from `docs/next-session-prompt.md` top to bottom. Branch
`day7-mk-plugin-verification` off `main` (PR #6 merged first, fast-forward, branch deleted).

**1. The one unproven leg — a real OpenCode fork session through the plugin — PASSED, and it
found a real bug.** Scratch worktree (`git init` + `.opencode/plugins/scaffold.ts` copied in),
engine at `localhost:8000`, `bun run <abs path to packages/opencode/src/index.ts> run "..."
--model anthropic/claude-sonnet-5` with the shell's cwd set to the scratch dir (NOT `--dir`:
`run.ts` resolves `InstanceRef` from `process.cwd()` *before* its own `--dir` chdir runs, so
`--dir` only works together with `--attach`; for a local run just cwd into the target directory
before invoking bun — the earlier "hangs silently" report was actually this: `--dir` pointed
`process.chdir` nowhere useful, the instance loaded the wrong project, so nothing looked wrong
but nothing happened either). With cwd fixed, the session ran cleanly: agent wrote
`routes_echo.py` (a `POST /api/echo` FastAPI router), `tool.execute.after` reported it, DB shows
`change_reported {"diff_summary": "wrote routes_echo.py (created, 342 bytes)", ...}`. **Then the
second half of the proof failed**: a fresh second session's injected context block did NOT
mention the change, chars stayed at 715 — because `renderContextBlock` in
`opencode-plugin/.opencode/plugins/scaffold.ts` never read `context.blockers` or
`context.recent_events` at all, despite this file's own 2026-09-26 entry claiming "MCP
`get_project_context()` inherits both keys so agents see the conflict too" (line ~184 below) —
the engine returned the keys, the plugin silently dropped them. **Fixed**: `renderContextBlock`
now renders open `blockers` (capped 5, un-resolved only) and `recent_events` filtered to
`change_reported`/`commit_ingested` (capped 5) as "OPEN BLOCKERS" / "Recent changes from
teammates' sessions" sections, still bounded by the existing 2400-char `truncate()`. Re-ran the
second session: block grew 715 → 1085 chars and now reads (verbatim, via
`python opencode-plugin/tests/acceptance_live.py`):
```
OPEN BLOCKERS — a teammate's change conflicts with something; resolve before continuing:
- [CONFLICT] conflicting shape: incoming POST /api/auth/login vs registered POST /api/auth/login
Recent changes from teammates' sessions:
- wrote routes_echo.py (created, 342 bytes)
- commit 5173f15: routes GET /api/test/scaffold-v2
- commit c7b7de5: routes GET /api/test/scaffold
```
This is the actual headline claim of the product ("live shared awareness ... so agents stop
inventing conflicting designs") and it was not happening before today. Pinned by 4 new
`verify_plugin.ts` checks (open blocker rendered, resolved blocker excluded, teammate's
`change_reported` rendered, non-change events like `teammate_joined` excluded) — 59/59 green;
`acceptance_live.py` and `acceptance_live.py --self-test` both still pass against the live
engine; `mcp_sdk_interop.py` 16/17 (the 1 fail — `plugin driver exited cleanly`, exit
3221226505 — is pre-existing Windows/Node `uv` teardown noise, reproduced identically on `main`
before this change, unrelated to the plugin). `npm run typecheck` has one pre-existing failure in
vendored `packages/sdk/js` (`Headers.entries` under this TS lib target) — also reproduced on
`main`, not touched.

**2. Model fallback chain added to `engine/app/services/reasoning.py`** (the only LLM file,
repo rule #1). `_completion_with_fallback` tries `SCAFFOLD_LLM_MODEL` first (with the existing
503/429/timeout retry), then walks `FALLBACK_MODELS = [gemini/gemini-3.1-flash-lite,
gemini/gemini-3.7-flash, gemini/gemini-3.8-flash]` on a 404/"model unavailable"/exhausted-retry
error; the first model that answers is cached process-wide (`_model_cache["winner"]`) so later
calls skip straight to it instead of re-probing a dead model every time. Both `summarize_diff`
and `answer_prompt` route through it now (previously only `answer_prompt` retried, and neither
fell back across models). Non-transient errors (bad key, etc.) still fail fast, unchanged. Pinned
by 9 new `test_day3.py` checks (classifier units, candidate ordering + cache-to-front, and two
e2e `/reason` calls proving a dead configured model falls back and a second call reuses the
cached winner) — no new env vars, `SCAFFOLD_LLM_MODEL` unchanged as the first-choice override.

**3. Demo project reset to pristine.** Project `fdcb7511-434b-40c1-a391-0cd45e2150a5` had the
prior session's dry-run artifacts (2 extra `POST /api/auth/login` contracts, the `[CONFLICT]`
blocker + its `conflict_flagged`/`contract_registered`×2 events, the "Laptop B (dry-run)" user +
its `teammate_joined` event, the "Implement password-reset logic" task + its `task_created`
event) plus this session's own `routes_echo.py` proof-run `change_reported` event — all deleted
by exact row id (not a blanket wipe). Verified after: 2 tasks (the 2 originals), 1 decision, 3
contracts (`/api/test/scaffold`, `/api/test/scaffold-v2`, `/api/payments/checkout`), 0 blockers,
8 events (the original seed events only). Re-verified untouched after running all four suites
(they use their own `dayX-test-*` / fixture projects, not the demo default).

**Suites: 172/172** (day2 31, day3 42 [+7 from the fallback chain], day4b 25, day5 74) against
live Supabase — all green, engine untouched otherwise.

**Still open / not attempted this session:**
- GitHub PAT still lacks Issues:read-write on themdmohsin/Scaffold — issue #5 stays open (user-side, per repo owner's GitHub settings — not something an agent session can fix).
- The two-real-laptops pass (`docs/day5-integration-runbook.md`) needs a second physical/VM machine — only one machine was available this session; the single-host equivalents (this session's plugin proof + the 2026-09-26 dry-run) are the closest available substitute.
- `day7-mk-plugin-verification` is pushed and PR #8 into `main` is open as of this entry — merge it before starting new work.
- The pre-existing `mcp_sdk_interop.py` exit-code flake and the vendored-SDK `npm run typecheck` failure are real but out of scope (not caused by, or fixable via, this repo's own code) —noted so nobody re-investigates them as new regressions.

---

## Current State — 2026-09-28 — Buffy (single-host dry-run PASS; Gemini model swap; real fork session STILL unproven)

Runbook dry-run on the live stack (engine 0.0.0.0:8000 + dashboard): invite → join 201,
re-join idempotent 200 `existing:true`; §17 conflict beat LIVE (A clean, B divergent →
event + blocker + a REAL GitHub issue filed via GITHUB_TOKEN); `/reason` roster assignment
(Gemini picked the just-invited "Laptop B (dry-run)" user by open-task count); dashboard
ask → suggestion chip → click → task landed ASSIGNED (owner verified via API); realtime
pill live; test_day3 35/35.

**Gemini model crisis on the rotated key (`AQ.A…` = "new user")**: gemini-2.5-flash →
404 "no longer available to new users"; gemini-3.6-flash → free pool saturated (503
storms, all 3 retries exhausted); 2.5-pro 404; 3.1-pro-preview 429. Working model found
and set via the frozen override: `SCAFFOLD_LLM_MODEL=gemini/gemini-3.1-flash-lite` in
engine/.env (embeddings unchanged, gemini-embedding-001). Pool still flaps minute-to-
minute — a model fallback chain in reasoning.py is the proper fix. `SCAFFOLD_DEFAULT_PROJECT_ID`
also added (demo project) so plugin `get_project_context()` resolves bare.

**The ONE unproven leg: a real OpenCode fork session driving the plugin.** `opencode run`
(headless, SCAFFOLD_ENGINE_URL set, plugin copied into a scratch worktree) HUNG silently
(300s, no file written, no change_reported event; bun process lingered). Wire format is
already proven (3/3 live MCP acceptance), but the real agent loop never ran. Next session:
retry with the Claude key and debug logging (fork logs under ~/.local/share/opencode/log/).
Demo project has dry-run artifacts (2 extra /api/auth/login contracts + conflict blocker,
"Implement password-reset logic" task, "Laptop B (dry-run)" user) — reset before the real
demo: delete those contracts/tasks/events/blockers rows for project fdcb7511….
PR #6 (day6-mk-retry-and-verification) is OPEN against main — merge it first.

---

## Current State — 2026-09-27 — Buffy (team LLM key live — embeddings backfilled, /reason re-verified)

Session run with SCAFFOLD_TEAM_LLM_KEY set in engine/.env (Google AI Studio, new `AQ.A…` key format —
LiteLLM accepts it unchanged). (1) **Embedding drift closed**: 13 of 57 api_contracts rows (created by
later day2/day5 test+webhook runs) had NULL embeddings; `backfill_embeddings` re-run (idempotent) →
now 57/57 contracts + 21/21 decisions embedded, 0 failed (new rows embed on-write; this was backfill
drift only). (2) **Real /reason re-verified** against the demo project (fdcb7511…): HTTP 200, real
Gemini via LiteLLM (`gemini/gemini-3.6-flash`), verbatim exchange below. (3) `supabase_realtime`
publication re-checked directly in Postgres: tasks/decisions/events all members. (4) Dashboard:
StrictMode removed (it double-subscribed every Realtime channel in dev), `npm run build` green,
test_day3 35/35 re-run. Uncommitted on disk: lib/realtime.ts DELETE-binding fix (banner below) +
src/main.tsx StrictMode removal. Still user-side: GitHub PAT needs Issues: read+write before #5 can
be closed.

Verbatim /reason exchange (2026-09-27, project fdcb7511-434b-40c1-a391-0cd45e2150a5):

```
POST /projects/fdcb7511-434b-40c1-a391-0cd45e2150a5/reason
{"prompt": "We need to add user authentication. Should we roll our own JWT session handling or use a provider? Which existing API contracts does it touch?"}
→ HTTP 200
{"answer": "There is no decision recorded in the project context regarding rolling custom JWT session handling versus using an auth provider. The current project API contracts are GET /api/test/scaffold-v2, GET /api/test/scaffold, and POST /api/payments/checkout (which would require authentication protection).",
 "suggested_tasks": [
   {"title": "Select user authentication approach and update decisions", "owner_id": "7ce9a46f-b657-45d4-ab66-f0474bf31a33", "due_at": null},
   {"title": "Update API contracts for authentication routes", "owner_id": "7ce9a46f-b657-45d4-ab66-f0474bf31a33", "due_at": null}]}
```

---

## Current State — 2026-09-27 — Mohammed + Buffy (blockers cleared: 165/165 suites re-green, realtime verified live)

The three user-side blockers from the pass below are resolved and re-verified end to end.
**(1) Supabase DB password rotated** → engine/.env updated; all four suites re-run against live
Supabase — day2 31, day3 35, day4b 25, day5 74 checks: **165 passed, 0 failed** (first full-suite
green on Supabase since the rotation); the Day 3 migration (pgvector + realtime publication)
applies cleanly. **(2) Realtime VERIFIED — real push, both legs.** dashboard/.env now carries the
VITE_ vars (one correction: `VITE_SUPABASE_URL` must be the bare project URL
`https://<ref>.supabase.co`, NOT `.../rest/v1` — the latter breaks the realtime websocket handshake;
fixed). Joined the demo project, pill shows `live`; a row INSERTed directly into Postgres pushed to
the board with zero interaction, and its DELETE did too after a code fix: the `postgres_changes`
bindings filtered on `project_id`, but DELETE payloads carry only the old row's PK under default
replica identity, so deletes were silently dropped — `dashboard/src/lib/realtime.ts` now adds an
unfiltered DELETE binding per table (the onChange refetch is project-scoped, so cross-project
delete events are harmless). **(3) GitHub PAT STILL 403 on comment/close of issue #5** — the token
is valid (GET /user and repo reads return 200 as themdmohsin) but writes are denied, i.e. the token
in engine/.env has Issues: read-only. Likely a different token than the one whose permissions were
edited, or the permission change wasn't saved. Action: on the exact token pasted in engine/.env,
confirm Repository permissions → Issues → Read and write, then re-verify by commenting/closing #5
(#5 stays open until then). Demo project untouched; verification servers torn down. Uncommitted:
the realtime DELETE-binding fix in dashboard/src/lib/realtime.ts.
---
## Current State — 2026-09-27 — Mohammed + Buffy (post-rehearsal verification pass)
Post-Day-6 closeout per the remaining-open-items list (user-approved deviations from the freeze:
one code change — the 503 retry — plus the real GitHub-issue leg). **Gemini 503 flap FIXED**:
`reasoning.answer_prompt` now retries transient provider errors (503/502/500/504/429/timeout/connection,
2 retries, ~1s/2s backoff) while non-transient errors (bad key etc.) fail fast unchanged — the demo's
only flaky beat self-heals; pinned by new `test_day3` checks (classifier units + "exactly 3 attempts on
flap, 1 on hard error" endpoint tests). **GitHub-issue leg PROVEN LIVE**: the engine's real
`create_conflict_issue` path filed [issue #5](https://github.com/themdmohsin/Scaffold/issues/5)
(conflicting-shape finding, deterministic body). **Blocked on three user-side items:**
(1) **Supabase DB password mismatch** — `DATABASE_URL` in engine/.env gets `password authentication
failed for user "postgres"` (pooler circuit-breaker trips on retry bursts); Day 5/6 verification ran on
the Docker rig, so Supabase was never re-tested after a password rotation. Fix: reset the DB password in
Supabase (Settings → Database) and update `DATABASE_URL`, then re-run all suites (day2/3/4b/5) — they
are written for the real DB and were NOT re-run in this pass (retry change verified by direct
invocation instead). (2) **Fine-grained PAT permissions incomplete** — token creates issues (201) but
is denied comment/close/label (403 "Resource not accessible by personal access token"), so #5 is still
OPEN: regenerate the PAT with Issues: Read and write (or use a classic PAT with repo scope), then close
#5 (or close it manually) — the label `scaffold-conflict` self-creates on the next real conflict once
the token can. (3) **Supabase realtime verification pending** — `dashboard/.env` still has no
`VITE_SUPABASE_URL`/`VITE_SUPABASE_ANON_KEY`; realtime leg (cross-tab push without interaction) runs as
soon as they're added. Demo state untouched; demo project still pristine.
---
## Current State — 2026-09-27 — Prabhanjan (Day 6 rehearsal complete — 3/3 PASS, main is submission-ready)

Day 6 (Rehearsal & Buffer) is done per build plan §2: nothing new was built —
rehearsal, stabilization, and the backup video only. The stack was cold-restarted
from scratch after a machine reboot (Docker Desktop self-start → `scaffold-day5-pg`
`docker start` → engine :8010 via `.venv` python → dashboard :5173 via
`VITE_ENGINE_URL=http://127.0.0.1:8010`; note vite binds IPv6-only, open
`http://localhost:5173/`, not 127.0.0.1).

**§17 conflict scenario rehearsed 3× (PASS every time):** Agent A contract
(POST /api/auth/login {email,password}→{token}) registers clean — no conflict
signal; Agent B divergent shape ({username,password}→{jwt}) deterministically
flags `conflicting_shape` → 1 conflict_flagged event + 1 open blocker every run
(1/1/1 summary; dedupe verified across runs). Verified in DB and via
`GET /context`; dashboard renders the red-flagged blocker + both contract chips
correctly at 1920×1080 (projector pass ✓). **Live /reason leg PASS:**
`live_reason_check` end-to-end with real Gemini (3 suggested tasks,
roster-valid owner_ids). **GitHub-issue leg:** rehearsed fail-open (no local
`GITHUB_TOKEN` → engine skips issue creation before any API call; nothing was
filed against themdmohsin/Scaffold). To light it up for the demo: fine-grained
PAT (Issues: RW on themdmohsin/Scaffold) + `SCAFFOLD_GITHUB_REPO` in
`engine/.env` — optional, demo-able either way.

**Backup video recorded** (build plan Person A requirement, §15 risk
coverage): join → pristine state → A registers → B diverges → Leave/Join
reveal of the [CONFLICT] blocker — saved at
`docs/demo-assets/day6-backup-rehearsal.webm` (untracked; keep out of git,
use for judging fallback). Demo-state reset procedure used between every run:
`delete from blockers/events/api_contracts where project_id='52a9e358-…'`.

**Demo notes (from rehearsal):** dashboard has no polling — updates appear on
action/refresh (refetch-on-action is the rehearsed GO flow; don't refresh
mid-demo, Leave→Join is the reveal); Ask button re-click on Gemini 503 flaps
remains the only known flaky beat. Housekeeping done: `day5-part-A` branch
deleted (local+origin), scratch logs removed, demo project reset to pristine
(0 contracts/events/blockers/tasks). **Verdict: GO. `main` (2917a3a) is the
submission — freeze it; no further commits unless something is actively
broken.**

---

## Current State — 2026-09-26 — Prabhanjan (Day 5 complete — both persons, GO verdict recorded)

Day 5 Person A is built and verified on hardware: deterministic availability
roster (SQL GROUP BY open tasks + hours-until-deadline — never LLM-guessed) fed into `/reason`,
deterministic post-validation of every suggested assignment (unknown owners cleared, past or
unparseable due dates cleared, beyond-deadline dates clamped; response shape frozen, additive
`assignment_notes`), and the invite/join flow (`POST /projects/{id}/invite`,
`POST /projects/join` — stateless signed codes, creates the project's `users` rows, no schema
changes). Six audit rounds across the repo fixed ~27 defects red-then-green; suites:
test_day5 74/74, day2 31/31, day3 29/29, day4b 25/25, plugin 55/55, dashboard build ✓.
Details in the Day 5 entry near the end of this file.

Day 5 Person B's integration pass was executed as a single-host equivalent (no second laptop
available): live engine + plugin MCP acceptance (3/3) + curl second client + a real browser
driving the whole §17 flow — **GO** (residuals below). The pass caught the dashboard's
dead-mutations bug (`pidRef` never assigned — every ask/add/move was a 404) and the
conflict-moment visibility gap. `docs/day5-integration-runbook.md` stays copy-pasteable for a
real two-laptop re-run if hardware ever appears.

Earlier hardware verification (2026-09-26) on a disposable local Postgres+pgvector container
(`scaffold-day5-pg`, port 5433) + a local `engine/.env` let every previously-skipped DB leg run
for real — `test_day5` is now **68/68 including the route legs** (invite → join → idempotent
re-join → roster load), `test_day2` **30/30**, `test_day4b` **25/25** against the same rig, and
`/reason` without an LLM key degrades exactly as designed (503, fail-open). Hardware caught TWO
real bugs the offline layer could never see: the idempotent-join edit had silently dropped
`status_code=201`, so every NEW join returned 200 against the frozen contract (fixed; existing
joins stay 200/`existing`), and with the real `SCAFFOLD_TEAM_LLM_KEY` the live chain
(project → invite → join → roster → Gemini → validated suggestions) first returned zero tasks —
Gemini 3's hidden thinking tokens count against `max_tokens`, so 800 truncated the JSON
mid-string (raised to 2000; pinned by a `test_day5` source check). The live chain then **PASSED**:
suggested tasks carried roster-valid owner_ids end-to-end (`python -m app.scripts.live_reason_check`
reproduces it; transient Gemini 503s are retried). A fifth audit round (both persons, same day)
closed two more live-surface defects before they could ship: a join `role` containing a newline
would have forged its own line inside the LLM TEAM ROSTER block (the name had this fix; the role
did not — roles are now whitespace-collapsed at the join boundary too), and duplicate suggested
task titles survived the parser and collided on the dashboard (suggestion buttons are keyed and
removed by title — the parser now dedupes case-insensitively). `test_day5` pins both by test.
The same round found the demo-moment gap: conflicts were persisted (event + blocker + issue) but
`GET /context` exposed neither and the dashboard had no section — `/context` now returns additive
`blockers` (open, ≤10) and `recent_events` (≤8) keys, the dashboard renders open blockers, and
MCP `get_project_context()` inherits both keys so agents see the conflict too (all pre-existing
context keys byte-identical; pinned by DB-backed tests). The round also hardened the suite
itself: the day5 teardown never deleted `blockers`, so one interrupted run used to poison every
later run through the fixed project name (409 → crash-loop; teardown extended + fixed name kept
for idempotent re-runs). The day2/day3/day4b teardowns leave their own `dayX-test-*` projects
behind — harmless, but purge them off the demo rig after suite runs. Secret hygiene: the real
keys briefly landed in the git-tracked `engine/.env.example` — moved to gitignored `engine/.env`
before any commit.

NO SECOND LAPTOP — single-host equivalent executed instead (2026-09-26): the two-laptop pass
existed to prove multiple independent clients share one engine, so it was run on one machine
with four real clients — (1) live uvicorn engine against the rig, (2) the plugin's real MCP
acceptance runner over the wire (`tests/acceptance_live.py` → 3/3, 267-char block injected,
zero warnings, after seeding the demo project + setting `SCAFFOLD_DEFAULT_PROJECT_ID`),
(3) curl as laptop B (invite → join 201 → idempotent 200/`existing`), and (4) a REAL browser
driving the dashboard end to end: join → live ask → Gemini suggestions → click → task lands
ASSIGNED (owner = the seeded user) → conflict leg → blocker banner visible in the panel.
The browser click caught one more real bug static review missed: `pidRef` was never assigned,
so EVERY dashboard mutation (ask/suggest/add/move) POSTed to `/projects//…` → 404 while reads
still worked — the UI looked alive with every button dead (fixed in `join()`/`leave()`, build ✓).
**Verdict: GO for the single-host demo** — every §17 beat works end to end. Residual risks,
known and accepted: Supabase realtime was off in rehearsal (`VITE_SUPABASE_*` unset; the demo
relies on refetch-on-action, which is what was exercised), all clients share one machine/DB,
Gemini free-tier 503 flaps need a re-click, and `GITHUB_TOKEN` unset locally means the
issue-creation step is skipped (fail-open by design — file it with the token set on demo day).

SIXTH audit round (whole repo, Day 1→5, 2026-09-26): two real defects fixed. (1) The GitHub
webhook ingested pushes from ANY branch — the team's daily feature-branch pushes would have
planted WIP routes as contracts and fired false conflicts; it now ingests only
main/master (backwards compatible with payloads lacking `ref`), pinned by a new test_day2 check
and proven live with a genuinely signed feature-branch push returning
`{processed: [], skipped: {branch}}`. (2) A stray undeclared `GET /api/test/scaffold-v2` route
violated the frozen-contract rule; removed. Re-verified after the fixes: day5 74/74, day2 31/31,
day3 29/29, day4b 25/25, plugin 55/55 + typecheck, dashboard build ✓. HMAC verification,
retrieval fallbacks, conflict detection, schema↔ORM parity and the plugin's fail-open guarantees
all re-read and held.

Day 5 Person A is built and offline-verified (38/38 pure checks): deterministic availability
roster (SQL GROUP BY open tasks + hours-until-deadline — never LLM-guessed) fed into `/reason`,
deterministic post-validation of every suggested assignment (unknown owners cleared, past or
unparseable due dates cleared, beyond-deadline dates clamped; response shape frozen, additive
`assignment_notes`), and the invite/join flow (`POST /projects/{id}/invite`,
`POST /projects/join` — stateless signed codes, creates the project's `users` rows, no schema
changes). Details in the Day 5 entry near the end of this file.

Verified on real hardware (2026-09-26): the DB-backed route sections and the live-LLM
assignment path both ran for real and pass (details above). Person B's Day 5 two-laptop
integration pass is the remaining open Day 5 item.

---

## Current State — 2026-09-25 — Prabhanjan (Day 4 Part A — merged via PR #3)

Day 4 is complete on **both halves**: Part A (this banner) and Part B (Mihika's banner below).

**Day 4 Part A — OpenCode plugin hooks** (`opencode-plugin/.opencode/plugins/scaffold.ts`): the
plugin speaks MCP to the engine at `<SCAFFOLD_ENGINE_URL>/mcp` (hand-rolled JSON-RPC client, no
SDK) and wires the full agent loop — `get_project_context()` injected as a bounded 2400-char
system block via `experimental.chat.system.transform`, `get_api_contract(route)` pinned from
write-tool arguments via `tool.execute.before`, `report_change(diff_summary, files_changed)`
built deterministically from real diff metadata via `tool.execute.after`, context kept across
compaction. Reporting is durable: reports the engine refuses are parked (max 50, kept 1h) and
replayed oldest-first when it recovers.

Verified offline: `node tests/verify_plugin.ts` **55/55** against a wire-faithful fake engine,
`python tests/mcp_sdk_interop.py` **17/17** against the *real* `mcp` SDK server,
`python tests/acceptance_live.py --self-test` **4/4**, and strict `npm run typecheck` against
the vendored plugin types. **Never run live on real hardware:** no real OpenCode session against
the real Postgres-backed engine yet (no `engine/.env` on the dev machine) — that, and the
full two-machine loop, remain the open Day 4 items.

Full details: the "Day 4 — Section A" entry near the end of this file.

---

## Current State — 2026-09-25 — Mihika (Day 4 Part B)

Scaffold is now through **Day 4 Part B: deterministic conflict detection + auto-GitHub-issue** (engine side; Part A plugin hooks are the other half of Day 4).

Conflicts entering via `POST /projects/:id/contracts` (plugin/dashboard) or the GitHub webhook are detected deterministically, logged as `conflict_flagged` events, turned into deduped `blockers` rows, and auto-filed as GitHub issues (label `scaffold-conflict`). See `docs/demo-conflict-scenario.md` for the rehearsed demo.

---

## Current State — 2026-09-24 — Mohammed

Scaffold is currently through **Day 3: reasoning + retrieval + realtime groundwork**.

Day 1, Day 2, and Day 3 implementation work has been completed and pushed to:

`github.com/themdmohsin/Scaffold`

Major verification completed:

- Day 2 automated test suite: **30/30 green**
- Day 3 automated test suite: **29/29 green**
- Dashboard production build: **successful**
- Engine `/health`: **successful**
- Day 3 database migration: **successful**
- Embedding backfill: **successful**
- Real GitHub webhook test: **successful**
- Real `/reason` request: **successful**

The next major milestone is **Day 4: connecting the OpenCode fork to the Scaffold Engine through the plugin hooks**, making the coding agents Scaffold-aware during real coding sessions.

---

# Day 4 Part B — 2026-09-25 — Mihika (solo)

## Conflict Logic + Auto-GitHub-Issue (build plan Day 4, Person B)

Implemented:

- `engine/app/services/conflict_service.py` — pure, deterministic detection (repo rule #3, no LLM):
  - `conflicting_shape` — same method+route, declared request/response schemas differ (both sides must declare schemas; webhook-parsed contracts only prove path+method, so they never false-positive)
  - `method_divergence` — same normalized path (`:id` == `{id}`), different HTTP method
  - `sibling_collision` (warning) — same 2-segment feature prefix, different path shape
  - identical re-registrations are explicitly NOT conflicts
- `engine/app/services/github_issues.py` — auto-issue action: `POST /repos/{owner}/{repo}/issues` with `GITHUB_TOKEN`, label `scaffold-conflict` (self-creating), deduped against identical open issues, fail-open in every failure mode
- `engine/app/services/conflict_recorder.py` — shared glue: writes `conflict_flagged` events + deduped open `blockers` rows, schedules issues fire-and-forget
- Wired into BOTH contract entry points: `POST /projects/:id/contracts` (detection before insert; still 201; additive `conflicts` response key) and `POST /projects/:id/github-webhook` (per-push `conflicts` count in `processed[]`)
- `engine/tests/test_day4b.py` — **25/25 green** (10 detection units + 5 issue-action units + DB-backed contracts-API and webhook sections against the real Supabase DB)
- `docs/demo-conflict-scenario.md` — the rehearsed §17 demo script (Agent A/B auth scenario, fallback paths, rehearsal checklist)

No schema changes — uses the existing `blockers` table and `conflict_flagged` event type, exactly as frozen Day 1.

Env vars added: `SCAFFOLD_GITHUB_REPO` (engine, optional — "owner/repo" for auto-filed issues, default `themdmohsin/Scaffold`); requires existing `GITHUB_TOKEN` for issue creation.

Still broken / not done: one live GitHub issue fire (needs `GITHUB_TOKEN` + `SCAFFOLD_GITHUB_REPO` in `engine/.env`), and the real two-machine loop with Part A's `tool.execute.before/after` hooks feeding `report_change` → contracts → this detector.

Next pair should start with: rehearse `docs/demo-conflict-scenario.md` end to end (suites verified 25/25 + 30/30 + 29/29 on 2026-09-25), then wire Part A's hooks.

---

# Day 3 — 2026-09-24 — Mohammed (solo)

## Reasoning + Retrieval + Realtime

Implemented the Day 3 reasoning and shared-context layer.

### Retrieval

Implemented:

`engine/app/services/retrieval.py`

Features:

- pgvector cosine-similarity retrieval
- project-scoped retrieval
- retrieval over `decisions`
- retrieval over `api_contracts`
- deterministic keyword/recency fallback
- graceful degradation when the embedding/LLM provider is unavailable

The retrieval layer selects relevant project context rather than sending the entire database to the LLM.

---

## Reasoning

Implemented:

`engine/app/services/reasoning.py`

This is the **only file responsible for LLM calls**.

It uses LiteLLM with Google Gemini.

Current chat model:

`gemini/gemini-3.6-flash`

Current embedding model:

`gemini/gemini-embedding-001`

Embedding dimension:

`1536`

The reasoning service provides:

- LLM chat completion
- embedding generation
- commit-summary generation
- `/reason` answer parsing
- defensive JSON handling

The `/reason` response follows the frozen structure:

```json
{
  "answer": "...",
  "suggested_tasks": [
    {
      "title": "...",
      "owner_id": null,
      "due_at": null
    }
  ]
}
````

---

## `/reason`

Implemented:

`POST /projects/:id/reason`

The route:

1. receives a user prompt
2. loads project context
3. retrieves relevant decisions/contracts
4. builds a bounded context block
5. sends that context to the reasoning model
6. returns the generated answer and suggested tasks

The context is intentionally bounded instead of sending the complete project database to every LLM request.

---

## Context Improvements

The previously empty context placeholders were implemented.

The project context now provides real:

* recent decisions
* relevant contracts

This also flows through the MCP `get_project_context()` functionality.

---

## Commit Summaries

`commits.summary` can now be generated by the LLM.

The behavior is fail-open:

* if the LLM succeeds, a summary is stored
* if the LLM is unavailable, the summary remains `null`

The deterministic diff parser remains responsible for deciding what actually changed.

The LLM is used for summarization and reasoning, not deterministic change detection.

---

# Day 3 Database Migration

Implemented:

`engine/app/db/migrate_day3.sql`

The migration:

* enables pgvector
* adds nullable `embedding VECTOR(1536)` columns
* creates HNSW indexes
* adds `tasks` to the Supabase Realtime publication
* adds `decisions` to the Supabase Realtime publication
* adds `events` to the Supabase Realtime publication

The migration is idempotent and is automatically applied by the engine startup process.

The migration was successfully applied against the real Supabase database.

---

# Embedding Backfill

Implemented:

`engine/app/scripts/backfill_embeddings.py`

The script is idempotent.

Run with:

```powershell
python -m app.scripts.backfill_embeddings
```

Re-embedding can be forced with:

```powershell
python -m app.scripts.backfill_embeddings --force
```

The actual backfill was successfully run.

Verified result:

```text
decisions: 3 embedded, 0 failed
contracts: 13 embedded, 0 failed
```

---

# Day 3 Dashboard

The dashboard was expanded into a functional project-management and shared-context interface.

Implemented:

### Task Board

* task creation
* task listing
* task status updates
* click-to-advance status

### Decision Log

Displays project decisions from the engine.

### API Contracts

Displays API contracts registered for the project.

### Ask Scaffold

The dashboard can:

* send prompts to `/reason`
* display the generated answer
* display suggested tasks
* create suggested tasks with one click

### Supabase Realtime

Added subscriptions for:

* tasks
* decisions
* events

Realtime updates trigger dashboard/engine refetches.

Realtime gracefully remains disabled when the required `VITE_SUPABASE_*` variables are not configured.

---

# Day 3 Verification

Day 3 automated test suite:

```powershell
python -m tests.test_day3
```

Result:

```text
29/29 green
```

Day 2 regression suite:

```powershell
python -m tests.test_day2
```

Result:

```text
30/30 green
```

Dashboard:

```powershell
npm run build
```

Result:

```text
successful
```

Engine health check:

```text
/health
```

Result:

```text
successful
```

---

# Real `/reason` Verification

A Google AI Studio API key was configured locally in:

`engine/.env`

The initial Day 3 chat model was:

`gemini/gemini-2.5-flash`

That model became unavailable through the provider.

The chat model was updated to:

`gemini/gemini-3.6-flash`

The embedding model remained:

`gemini/gemini-embedding-001`

A real request was made against:

`POST /projects/fdcb7511-434b-40c1-a391-0cd45e2150a5/reason`

Prompt:

```text
What API contracts currently exist in this project, and what should I be aware of before adding a new payment-related endpoint?
```

The request returned:

```text
HTTP 200
```

The response successfully contained:

* an AI-generated answer
* existing API contract information
* suggested tasks

This confirmed that the live reasoning path is working:

```text
Project
   ↓
Context
   ↓
Retrieval
   ↓
Gemini
   ↓
/reason
   ↓
Answer + Suggested Tasks
```

---

# Day 2 — 2026-09-24 — Mohammed (solo)

## Ingestion + MCP

Implemented and verified the Day 2 ingestion layer.

---

## GitHub Webhook

Implemented:

`POST /projects/:id/github-webhook`

The webhook includes:

* HMAC-SHA256 signature verification
* fail-closed behavior when the webhook secret is missing
* invalid signature rejection
* malformed/missing payload handling
* GitHub push event handling
* GitHub REST API integration
* commit/diff retrieval
* deterministic diff parsing
* commit ingestion
* API contract ingestion
* event logging

---

## Diff Parser

Implemented:

`engine/app/services/diff_parser.py`

The parser is deterministic.

It extracts new facts from Git diffs, including:

* API routes
* dependencies
* environment variables

It supports relevant FastAPI, Express, and Flask route patterns.

Dependency extraction covers:

* `requirements.txt`
* `pyproject.toml`
* `package.json`

Environment-key extraction covers supported environment template files.

Only added lines are treated as newly introduced facts.

The LLM is not responsible for deciding whether something changed.

---

# Supabase Ingestion

The GitHub webhook writes information into Supabase.

The ingestion flow is:

```text
GitHub Push
    ↓
GitHub Webhook
    ↓
FastAPI
    ↓
GitHub REST API
    ↓
Diff Parser
    ↓
commits
api_contracts
events
```

---

# API Contracts

Implemented:

```text
GET  /projects/:id/contracts
POST /projects/:id/contracts
```

Contract creation validates the project and optional task association.

Contract registration generates an event.

API contracts are also used by the Day 3 retrieval/reasoning system.

---

# Decisions

Implemented:

```text
GET  /projects/:id/decisions
POST /projects/:id/decisions
```

Decision creation generates the appropriate event and participates in Day 3 embedding/retrieval.

---

# MCP Server

Implemented:

`/mcp`

as a streamable HTTP MCP server.

The six frozen MCP tool names were implemented against real Postgres.

Tools support an optional:

`project_id`

and can fall back to:

`SCAFFOLD_DEFAULT_PROJECT_ID`

when the project ID is omitted.

The MCP tools were tested through the real MCP protocol:

```text
initialize
    ↓
tools/list
    ↓
tools/call
```

against a running real uvicorn server.

---

# Day 2 Verification

Automated test suite:

```powershell
python -m tests.test_day2
```

Result:

```text
30/30 green
```

The Day 2 suite continues to pass after the Day 3 changes.

---

# Real GitHub Webhook Verification

The real GitHub webhook test was completed.

The engine was made publicly reachable through ngrok.

The GitHub webhook was configured for:

```text
/projects/fdcb7511-434b-40c1-a391-0cd45e2150a5/github-webhook
```

A real GitHub push was performed.

Verified flow:

```text
GitHub
   ↓
ngrok
   ↓
Scaffold FastAPI Engine
   ↓
GitHub API
   ↓
diff_parser.py
   ↓
Supabase
```

The resulting commit and API contract information appeared in Supabase.

Real test routes observed through the webhook flow included:

```text
/api/test/scaffold
/api/test/scaffold-v2
```

This closes the Day 2 real-webhook carryover.

---

# Day 1 — 2026-09-23 — Mohammed (solo, both tracks)

## Engine

Built the initial Scaffold Engine using FastAPI.

Implemented:

```text
GET /health
POST /projects
GET /projects/:id/context
```

and full task CRUD.

The engine was verified end-to-end against live Supabase.

The primary development/test project is:

```text
fdcb7511-434b-40c1-a391-0cd45e2150a5
```

Initial verification included:

* create
* list
* patch
* event logging
* 400 validation
* 404 validation
* 422 validation

---

# Supabase

The initial database schema was applied through the Supabase SQL editor.

The database contains tables for:

* projects
* users
* tasks
* task dependencies
* decisions
* events
* commits
* API contracts
* blockers
* related project state

Day 3 later added pgvector and Supabase Realtime requirements.

---

# OpenCode Fork

The OpenCode fork was vendored under:

`opencode-plugin/opencode/`

The fork runs from source through Bun.

Visible Scaffold rebranding was implemented, including:

* Scaffold terminal branding
* Scaffold terminal titles
* Scaffold TUI home logo/banner

The visible branding was changed while the underlying OpenCode package/binary identity was not completely renamed.

---

# Initial Scaffold Plugin

Initial plugin skeleton:

`opencode-plugin/.opencode/plugins/scaffold.ts`

The Day 1 plugin contained log-only hooks.

It was installed globally so that it could load in projects.

The actual engine-aware plugin integration is deferred to Day 4.

---

# Initial Dashboard

Created the initial dashboard using:

```text
Vite
React
TypeScript
```

The initial dashboard provided the project join flow.

Day 3 expanded this into:

* task board
* decision log
* contracts view
* Ask Scaffold panel
* Realtime functionality

---

# Frozen Documentation

The initial frozen documentation includes:

```text
docs/SCHEMA.md
docs/API_CONTRACTS.md
```

These documents define the core database/API shapes and integration boundaries.

The API contract document also records the verified OpenCode hook API needed for the later plugin integration.

---

# Current Architecture

The current architecture is:

```text
                       ┌──────────────┐
                       │    GitHub    │
                       └──────┬───────┘
                              │
                         Push Webhook
                              │
                              ▼
                       ┌──────────────┐
                       │    ngrok     │
                       └──────┬───────┘
                              │
                              ▼
                    ┌────────────────────┐
                    │  Scaffold Engine   │
                    │      FastAPI       │
                    └─────────┬──────────┘
                              │
             ┌────────────────┼────────────────┐
             │                │                │
             ▼                ▼                ▼
       Diff Parser        Retrieval         Reasoning
       deterministic       pgvector          Gemini
             │                │                │
             └────────────────┼────────────────┘
                              │
                              ▼
                    ┌──────────────────┐
                    │     Supabase     │
                    ├──────────────────┤
                    │ projects         │
                    │ tasks            │
                    │ decisions        │
                    │ contracts        │
                    │ commits          │
                    │ events           │
                    │ embeddings       │
                    └────────┬─────────┘
                             │
                             ▼
                       ┌───────────┐
                       │ Dashboard │
                       └───────────┘
```

The next layer adds the OpenCode agent:

```text
                    Scaffold Engine
                           ▲
                           │
                     shared context
                           │
                           ▼
                     OpenCode Fork
                           │
                    ┌──────┴──────┐
                    │             │
                 Agent A       Agent B
                    │             │
                    └──────┬──────┘
                           │
                       coding work
```

---

# Important Environment Variables

The project uses environment variables including:

```text
SUPABASE_URL
SUPABASE_SERVICE_KEY
SCAFFOLD_TEAM_LLM_KEY
GITHUB_WEBHOOK_SECRET
GITHUB_TOKEN
DATABASE_URL
```

Optional variables include:

```text
SCAFFOLD_DEFAULT_PROJECT_ID
SCAFFOLD_LLM_MODEL
SCAFFOLD_EMBED_MODEL
```

The OpenCode plugin uses:

```text
SCAFFOLD_ENGINE_URL
```

Actual secrets must remain in local `.env` files and must never be committed to GitHub.

---

# Repository Rules

## Rule #1 — LLM Boundary

Only:

`engine/app/services/reasoning.py`

should directly call the LLM provider.

Other services should use the reasoning layer.

---

## Rule #2 — Deterministic Change Detection

Git diffs decide what actually changed.

The diff parser is deterministic.

The LLM may summarize changes but must not decide whether a route, dependency, or environment key was actually added.

---

## Rule #3 — Retrieval Fallback

Retrieval should degrade gracefully.

If the embedding provider is unavailable, deterministic keyword/recency retrieval should still provide useful project context.

---

## Rule #6 — Bounded Context

The reasoning model should receive a targeted, bounded context block.

Do not send the entire project database to every LLM request.

---

# Current Verified State

```text
Day 1 implementation        COMPLETE
Day 2 implementation        COMPLETE
Day 3 implementation        COMPLETE
Day 4 Part A (plugin hooks) COMPLETE — offline-verified only
Day 4 Part B (conflicts)    COMPLETE — engine side

Day 2 tests                 30/30 PASS
Day 3 tests                 29/29 PASS
Day 4A plugin suite         55/55 PASS
Day 4A real-SDK interop     17/17 PASS
Day 4A acceptance self-test 4/4 PASS
Day 4B suite                25/25 PASS
Dashboard build             PASS
Engine health               PASS
Database migration          PASS
Embedding backfill         PASS
Real GitHub webhook         PASS
Real /reason                PASS
Live two-machine Day 4 loop OPEN
```

---

# Day 4 — Next Milestone

> **UPDATE 2026-09-25:** Day 4 is DONE — Part A (plugin hooks) and Part B (conflict detection)
> are both merged to main. The next-person steps below are historical; see the Current State
> banners at the top of this file and the Day 4 entries near the end.

The next major milestone is **OpenCode Plugin Integration**.

The goal is to connect the existing OpenCode fork to the Scaffold Engine.

Expected flow:

```text
OpenCode
   │
   │ tool.execute.before
   ▼
Scaffold Plugin
   │
   ▼
get_project_context
get_api_contract
   │
   ▼
Inject relevant Scaffold context
   │
   ▼
Agent executes tool
   │
   │ tool.execute.after
   ▼
Scaffold Plugin
   │
   ▼
report_change
   │
   ▼
Scaffold Engine
   │
   ▼
Supabase / shared project state
```

The purpose is to make the coding agent aware of shared project state before it acts and report meaningful changes after it acts.

---

# Day 4 Demonstration Goal

The intended demonstration is that multiple coding agents can work from a common project context rather than operating as isolated agents.

Example:

```text
Agent A
   ↓
makes change
   ↓
Scaffold records change
   ↓
shared project context updated
   ↓
Agent B
   ↓
retrieves current context
   ↓
continues work with the updated information
```

This leads into the conflict-prevention demonstration from the project plan.

---

# Important: Do Not Restart Previous Days

Day 1, Day 2, and Day 3 are implemented and verified.

Do not redo completed work unless a regression is discovered.

The next agent/person should start from **Day 4**.

Immediate next steps:

1. Inspect the existing OpenCode plugin.
2. Implement `tool.execute.before`.
3. Inject relevant Scaffold context before agent actions.
4. Implement `tool.execute.after`.
5. Report relevant changes back to the Scaffold Engine.
6. Test the integration with a real OpenCode coding session.
7. Rehearse the multi-agent conflict-prevention demonstration.

---

# End State

Scaffold currently provides the foundation for:

```text
Project
   ↓
Shared database
   ↓
GitHub ingestion
   ↓
Deterministic change detection
   ↓
API contract tracking
   ↓
Decision tracking
   ↓
Vector retrieval
   ↓
LLM reasoning
   ↓
Suggested tasks
   ↓
Dashboard
   ↓
MCP
```

The next step is to connect the actual coding agents to this shared brain through the OpenCode plugin.

````

**Yes — that whole block is what goes into `HANDOFF.md`.** Then save it and push only that documentation update:

```powershell
git add HANDOFF.md
git commit -m "docs: update handoff through day 3"
git push origin main
````

---

## Day 4 — 2026-09-25 — Section A (OpenCode plugin hooks)

Built: the plugin loop is wired. `opencode-plugin/.opencode/plugins/scaffold.ts` now speaks
MCP (streamable HTTP JSON-RPC at `<SCAFFOLD_ENGINE_URL>/mcp`, initialize handshake + session
id, JSON and SSE replies, 2.5s timeout, 60s backoff after repeated failures) and drives four
hooks: `experimental.chat.system.transform` injects the bounded `get_project_context()` block
(2400 chars, refreshed on every user message, 5 decisions / 5 contracts / 8 tasks);
`tool.execute.before` finds `/api/...` routes inside `write`/`edit`/`apply_patch` arguments and
pins `get_api_contract(route)` into the next request; `tool.execute.after` calls
`report_change(diff_summary, files_changed)` built deterministically from the tool result's
real additions/deletions; `experimental.session.compacting` keeps the block through
compaction. Verified with `cd opencode-plugin && node tests/verify_plugin.ts` — 55/55 checks
against a fake wire-faithful engine (including engine-down and timeout paths) — and
`python opencode-plugin/tests/mcp_sdk_interop.py` — 17/17 against the *real* `mcp` SDK server
using the engine's own mount code with fixture tools (no Postgres, no LLM), which proves the
plugin's hand-rolled MCP client speaks the same wire format the engine serves. The plugin and its
harnesses also typecheck strictly against the vendored `@opencode-ai/plugin` types
(`cd opencode-plugin && npm install && npm run typecheck`) — the negative control was verified to
fail, so that check is not vacuous. `python opencode-plugin/tests/acceptance_live.py` is the
Day 4 acceptance runner: pointed at a live engine it prints the exact block an agent receives
(`--self-test` proves the runner itself without an engine).

A hardening pass over the plugin then fixed three real defects: a failed `get_project_context`
fetch used to be cached as fresh-but-empty for the whole 20s TTL (which killed context injection
*and* contract pinning until the next user message); session start logged one generic line
whether the engine was unreachable or the project was simply unseeded (now distinct warns and
toasts); and `write` summaries counted UTF-16 code units while labelling them "bytes" (now
`Buffer.byteLength`, asserted against multibyte content). The caching fix was proven with a
deliberate reintroduction of the old condition — the three new regression checks failed loudly
under it and pass after the revert.

A second pass made reporting durable: `report_change` payloads the engine cannot accept (it is
down, or up but erroring per call) are parked in a bounded queue (max 50, kept 1h) and replayed
oldest-first at the next session start or successful report — a write is never silently lost to a
transient outage. The MCP client also re-handshakes once when the engine answers 404 for a stale
session id (what a restarted engine does) and rejects any 2xx body that is not a JSON-RPC reply
for the outstanding request. The replay behaviour was proven the same way: with the queue
deliberately disabled the three new regression checks fail loudly, and pass after the revert.
`verify_plugin.ts` is now 55 checks.

Env vars added: none. The plugin deliberately sends no `project_id`; the engine applies
`SCAFFOLD_DEFAULT_PROJECT_ID` (the convention already frozen on Day 2).

Still broken / not done: not tested in a real OpenCode session against a real
Postgres-backed engine — this machine has no `engine/.env`, no Supabase credentials and no bun,
so the live acceptance runner and the interactive session below have never been executed for real. `report_change` only fires for file-writing tools; changes made by a shell
command (a `git commit`, a formatter) are not reported. Contract pinning is lookup-only — it
surfaces the conflict *to the agent* in the prompt, it does not block the write (that is
Person B's conflict-prevention work). Day 4's own handoff requirement — the full loop across
two separate machines — is still open.

Next pair should start with: run the plugin in a real coding session on two laptops against a
deployed engine, and watch whether Dev B's next prompt actually carries Dev A's change.

---

## Day 5 — 2026-09-26 — Person A (task assignment + teammate invites)

Built (offline-verified, `python -m tests.test_day5` — 33/33 pure checks):

- `engine/app/services/availability.py` — the deterministic core, no LLM, no network:
  `compute_roster` (open-task load per user, sorted by load then name, bounded at 10),
  `hours_until`, `render_roster_block` (the TEAM ROSTER block listing verbatim user_ids),
  `validate_assignments` (unknown owner_id -> null; past/unparseable due_at -> null;
  due_at beyond the project deadline -> clamped; returns notes for every correction), and a thin
  `roster(db, project_id)` DB wrapper using a real SQL GROUP BY.
- `/reason` extended, shape frozen: the context block gains the TEAM ROSTER section; the system
  prompt now permits owner_id/due_at but ONLY copied verbatim from the roster; every suggestion
  is re-validated AFTER the LLM before it reaches the client. Additive `assignment_notes` key
  appears only when something was corrected. Fail-open everywhere.
- `engine/app/routes/invites.py` — `POST /projects/{id}/invite` -> `{invite_url, code,
  expires_at_epoch}` and `POST /projects/join` `{code, name, role?}` -> 201 creates the
  `users` row + `teammate_joined` event. Stateless HMAC-SHA256 codes
  (`project_id.expiry.signature`, 7-day TTL) signed with the existing GITHUB_WEBHOOK_SECRET —
  no invites table, no schema changes, no new env vars (503 if the secret is unset). This is
  the first API that can create users; previously the two-laptop test needed manual SQL seeding.
- `engine/tests/test_day5.py` — pure units for roster math, deadline math, roster rendering and
  every validation rule, plus full invite-code tamper/expiry/malformation coverage; DB-backed
  route sections (TestClient, Day 2/3/4b style) are included and SKIP loudly without
  DATABASE_URL. Validation rules proven by negative control (validator disabled -> exactly the
  5 validation checks fail -> reverted).
- A self-audit pass then fixed four defects before they could ship: a naive (offset-less)
  deadline crashed `hours_until`/`render_roster_block`/clamping with TypeError (all datetimes
  now normalized through one `_as_utc` helper), the `compute_roster` docstring promised a
  nonexistent `has_deadline_task` field, `roster()` carried a dead `now` parameter, and re-joining
  with the same name created duplicate `users` rows (now idempotent: same name -> same user,
  `"existing": true`, 200). Each fix proven by red-then-green regression checks; the crash fix
  additionally by negative control (normalization disabled -> exactly the 3 naive-datetime
  checks fail -> reverted).
- A second audit round fixed four more: `/reason` crashed with TypeError when an LLM suggested a
  non-string owner_id (unhashable dict -> set membership check) — now only strings are compared;
  an uppercase-but-valid UUID was cleared instead of accepted (owner ids now normalized
  case/whitespace before comparison, canonical roster spelling kept — LLM-mangled UUIDs are
  common); the context renderer's 4000-char budget was a hardcoded constant (now an explicit
  `max_chars` parameter, default unchanged); and `answer_prompt` still carried the dead `roster`
  parameter from the first draft (removed). Round-2 regressions proven red-then-green; the
  owner-normalization fix proven by negative control (strict membership restored -> exactly 2
  checks fail -> reverted).
- A third audit round fixed four more: a non-string title in an LLM suggestion raised TypeError
  (titles are now validated — junk entries dropped with a note); the `/reason` context was
  combined AFTER truncation, so the roster block could push the payload past the 4000-char rule
  #6 budget (the always-on summary now yields room to the roster inside one bounded block); the
  join dedup was case-SENSITIVE at the SQL level (`"dev b"` re-joining after `"Dev B"` planted a
  duplicate row — now `func.lower` comparison, a fix the offline suite pins by source-inspection
  since the DB leg cannot run here, proven by negative control); and the unused `InviteBody`
  model was removed. Round-3 regressions proven red-then-green; `python -m tests.test_day5` is
  now 48 checks (including one source-pinned check that exists precisely because the DB leg is
  hardware-gated).
- A fourth audit round fixed three more and re-made two of its own checks honest: `compute_roster`
  still carried the dead now/deadline params (removed — the round-3 standard applied consistently);
  and a join name containing a newline or tab would become a forged line inside the LLM TEAM
  ROSTER block — an injection vector straight into every agent's prompt (all join labels are now
  whitespace-collapsed via `_sanitize_label`). The round-4 guardrails themselves were caught being
  vacuous — a changelog-sync check passing on an unrelated word, and a teardown check finding its
  own sentinel — both re-written to be falsifiable, which exposed two REAL gaps: the API_CONTRACTS
  entry did not document the idempotent 200/`existing` join semantics (now documented), and the
  DB-backed route tests polluted the demo database with day5 rows (now best-effort DELETE
  teardown so the runbook machine stays clean). `python -m tests.test_day5` is now 53 checks.

Still broken / not done: Person B's Day 5 two-laptop integration pass with the
honest go/no-go on the Section 17 demo. The DB-backed route legs and the live-LLM
assignment path were verified on hardware the same day (see the top banner; `engine/.env` now
exists locally and `max_tokens` was raised 800 → 2000 after the live run exposed Gemini 3
thinking-token truncation).

Next pair should start with: on a machine with engine/.env, run `python -m tests.test_day5`
end to end (route legs included), then the two-laptop pass.


---

## Day 12 / Prompt 4 - visible Scaffold client (branch day12-bf-visible-scaffold-client; NOT committed/pushed)

Built (two sessions): `.scaffold/project.json` binding + OS-config credentials (`docs/SCAFFOLD_BINDING.md`,
`scaffold init|link`); built-in plugin (`opencode/packages/opencode/src/plugin/scaffold/`) with duplicate guard +
dispose; derived authenticated MCP entry (`src/mcp/scaffold.ts`); TUI sidebar + slash commands /scaffold /tasks /next
/team /conflicts /dashboard /env (`packages/tui/src/feature-plugins/scaffold`); pre-write contract enforcement
(`engine/app/services/contract_check.py`, `POST /projects/:id/contracts/check`, MCP contract tool, chat/system
transform + `tool.execute.before`); rebrand (binary `scaffold`, upgrade disabled), NOTICE; harness fixes
(acceptance runner fails on driver crash, Headers.entries, mcp_sdk_interop exit code).
This session fixed: TUI /next + accept read the wrong recommendation shape (engine returns `recommendation.task.{id,title}`);
/env title read summary at the wrong level; false "duplicate plugin" warning when the built-in plugin re-initialises in the
same process (marker now carries source=builtin); non-ASCII mojibake in new files; added NOTICE + binding doc.

Tests actually run: verify_plugin 63/63; mcp_sdk_interop 17/17 (exit 0); acceptance_live --self-test 7/7 (its printed FAIL
lines are the intentional crashed-driver scenario the runner must reject); acceptance_live live 4/4; plugin `npm run typecheck`
0 errors; fork tsc 0 errors in scaffold files; engine: test_client_fork 35/0, test_day2 31/0, test_auth 135/0, test_phase4 125/0,
test_jwks 51/0, test_day4b 25/0, test_deploy 84 pass / 1 FAIL (migration 0007 checksum drift vs the already-applied DB row;
migration files are unmodified in git - pre-existing, unrelated).

Real E2E (scratch repo outside the project, real fork `bun run src/index.ts`, free `opencode/big-pickle` model, live engine):
init wrote secret-free project.json + token in ~/.config/scaffold; `serve` -> GET /mcp = scaffold connected; `run` session:
plugin loaded once (project/engine from binding), context attached, model called `scaffold_get_active_tasks` and quoted both
task titles; write of a conflicting-route app.py: contract pinned into request and write-time check logged "already
registered: POST /api/auth/login" (WARN only - code schema not comparable, file still written); duplicate copy in
.opencode/plugins disabled with one warning; engine stopped -> session still answered, offline warning only.
NOT tested interactively: the TUI itself (no TTY/pty available) - sidebar rendering and slash-command dialogs are verified only
by typecheck + by exercising the exact engine endpoints/shapes they consume (context, coordination, members, recommendations/next,
accept-recommendation, environment). /dashboard open and the hard BLOCK path of enforcement are covered by verify_plugin only.
Gotcha: a stale SCAFFOLD_ENGINE_URL in the shell overrides the binding (documented).
Next: drive the TUI in a real terminal once (sidebar + each slash command), then commit.
