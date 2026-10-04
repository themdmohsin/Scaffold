# Onboarding & secure environment transfer (Prompt 5)

Goal: nobody pastes a `.env` into chat. A teammate runs **one command**, signs in
in the browser, and receives only the variables they are granted -- as a
git-ignored file or, preferably, injected straight into one process.

```
owner: create project -> define variables -> grant access -> invite
teammate:  scaffold join "<link>"  ->  scaffold env status  ->  scaffold env pull
                                                        or ->  scaffold run -- <cmd>
```

## Teammate quick start

1. The owner creates an invite (dashboard -> Team, or the guided setup at
   `/projects/:id/setup`) and sends you the one-line **Connect your client**
   command. It contains an invite code and the engine URL -- no password, token
   or value.
2. In the project's repo run it:

   ```
   scaffold join "https://<dashboard>/join/<invite-code>?engine=https://<engine>"
   ```

   `scaffold join` previews the invite (unauthenticated, value-free), opens your
   browser to sign in with Supabase, you click **Approve** after checking the
   6-character confirmation code matches, and the CLI stores your personal access
   token (PAT) and writes `.scaffold/project.json`.
   Add `--clone` to clone the project's GitHub repo first (only when you ask),
   `--no-browser` to print the URL instead of opening it.
3. `scaffold env status` -- metadata only (granted / not granted / requested).
4. Either
   - `scaffold run -- npm run dev` -- injects your granted variables into that
     child process; **no file is written** (preferred), or
   - `scaffold env pull` -- writes `.env.scaffold` (mode 600, auto-added to
     `.gitignore`, never `.env`).
5. `scaffold hooks install` -- blocks commits containing a pulled secret value.
6. Missing a variable? `scaffold env request <KEY>`; the owner approves in the
   dashboard (Environment -> Access requests) or in the TUI `/env` view.

## Commands

| Command | What it does |
| --- | --- |
| `scaffold join <invite>` | browser-assisted sign-in, accept invite, store PAT, write binding |
| `scaffold env status` | per-variable access state for **you**; never values |
| `scaffold env pull` | write granted variables to `.env.scaffold` |
| `scaffold env template [--output f]` | names only (`KEY=`), never values |
| `scaffold env request <KEY> [--note ..]` | file an access request |
| `scaffold run -- <cmd> [args]` | run `<cmd>` with granted variables in its environment; exit code/signals preserved |
| `scaffold hooks install \| uninstall \| scan --staged` | local pre-commit secret guard |

Remote secret retrieval requires **HTTPS**. `http://` is accepted only for
loopback (`localhost`, `127.0.0.1`, `::1`) or when `SCAFFOLD_ALLOW_INSECURE_ENGINE=1`
(dev only).

## How `scaffold join` authenticates

Supabase Auth has no native OAuth device-code grant for custom CLIs, so Scaffold
uses a browser-assisted loopback flow built on the existing JWT/PAT model. It is
a custom protocol, not RFC 8628:

1. CLI -> `GET /invites/:code` (value-free preview: project name, repo, dashboard URL).
2. CLI -> `POST /auth/cli/device-start` -> one-time `device_code` (stored hashed,
   10-minute TTL, single use) + a confirmation `user_code`. The CLI starts a
   listener on `127.0.0.1:<random port>`.
3. Browser opens `<dashboard>/cli-auth#device_code=..&user_code=..&port=..&state=..&invite=..`.
   Parameters are in the URL **fragment**, which is never sent to a server.
4. The user signs in (Supabase) and clicks Approve. The dashboard (with the user's
   own JWT) redeems the invite and calls `POST /auth/cli/exchange`, which mints a
   project-scoped PAT (`scopes: env:pull, mcp`) and returns it **once**.
5. The page POSTs `{state, token}` to `http://127.0.0.1:<port>/callback`. The CLI
   accepts exactly one request whose `state` matches (constant-time) and whose
   `Origin` is the dashboard's, verifies the PAT with `GET /auth/me`, then stores it.
6. The PAT is never printed, never rendered in the page, and never written to
   `.scaffold/project.json`.

Limitations: the approving browser must be on the same machine as the CLI
(loopback). Some browsers block `https` pages from calling `http://127.0.0.1`
(mixed-content / Private Network Access); Chrome, Edge, Firefox and Safari allow
loopback as a "potentially trustworthy" origin, but if a browser blocks it the
CLI times out after 10 minutes and you re-run `scaffold join`. A CLI-minted PAT
acts as the human who approved it (their own grants), not as a separate agent.

### Credential storage

| Platform | Store | Status |
| --- | --- | --- |
| Windows | DPAPI (per-user) ciphertext in `<config>/credentials.dpapi.json` | implemented, tested |
| macOS | login keychain via `security` | implemented, **not tested** |
| Linux | libsecret via `secret-tool` | implemented, **not tested** |
| any | `<config>/credentials.json`, chmod 600 | implemented, tested |

`SCAFFOLD_CREDENTIAL_STORE=file` forces the file fallback. The macOS `security`
CLI only accepts the token as an argument, so it is briefly visible in the
process list on that platform.

## Access model

A grant ties one variable to one **subject**: a user, a role (`owner|admin|member`),
a group, or **all** active members, with optional **expiry** and revocation
(`environment_access` + `subject_type/subject_id/expires_at/revoked_at`;
migration `0008`). Existing per-user grants keep working unchanged.

Resolution is deterministic (no LLM): among a caller's *active* (not revoked, not
expired) matches, the most specific subject wins -- **user > group > role > all** --
then the latest expiry, then newest. Seeing a variable's *name* never implies
access, and owners are not exempt from grants.

Owner/admin routes (all additive): `POST /environment/access/subject/{variable_id}`,
groups CRUD under `/environment/groups`, `GET /environment/requests`,
`POST /environment/requests/{id}/decision` (approve with optional expiry, or
deny; only `pending` rows flip, so retries are safe), `DELETE /environment/access/{grant_id}`
(revoke, effective on the next request), `POST /environment/rotate-key` (owner).
Member routes: `GET /environment/my-access`, `POST /environment/requests`.

## Auditing

Every sensitive operation writes an `events` row (`GET /environment/audit`):
retrieval, denied retrieval, request, approval, denial, grant, revoke, rotation,
template download, and relevant failures. Payloads hold metadata (who, which
variable name, grant id, subject) and **never** a value; exception text is not
copied into events or responses.

## Secret store, rotation, KMS / Vault

`app/services/secret_store.py` defines a `SecretStore` protocol
(`set_value`, `get_value`, `clear_value`, `store_ok`) selected by
`SCAFFOLD_SECRET_BACKEND`:

- `pgcrypto` (default): AES-256 PGP symmetric encryption inside Postgres; the key
  lives in `scaffold_secrets.keyring`, which only the engine's DB role can read.
- `supabase-vault`, `external-kms`: **registered drop-in points only -- not
  implemented.** Selecting one makes the store raise `SecretStoreUnavailable`
  (HTTP 503 on secret routes). Unknown names fail closed too, and startup
  validation rejects them.

To add a backend, implement the protocol and register it in `get_store()`:
Vault -> store ciphertext/ids via `vault.create_secret` / `vault.decrypted_secrets`;
KMS -> envelope encryption (a per-row data key wrapped by the KMS, wrapped key in
`environment_secrets.encrypted`, key id in `key_id`). Plaintext must only ever
cross process memory for the duration of one request.

**Rotation** (`POST /environment/rotate-key`, owner): creates a new keyring row
(key bytes generated inside Postgres) and re-encrypts that project's rows
server-side. **Lazy re-encryption**: any read of a row wrapped by a non-active key
first re-wraps it to the active key and persists it, then decrypts; failure is
fail-closed. Plaintext never leaves the database during re-encryption, and is never
logged.

## Local secret scanning

Deterministic and **local**; secret values are never sent to the engine.

- **In-session guard** -- the built-in plugin's `tool.execute.before` blocks
  `write`/`edit`/`multiedit`/`apply_patch`/`bash` calls whose content contains a
  value from the repo's `.env.scaffold`. Message: *"Scaffold blocked this write
  because it appears to contain a protected environment secret."* It never
  reveals which secret, its value, or where. `.env.scaffold` itself and
  git-ignored files are allowed (so `env pull` keeps working). Values under 8
  characters, short numerics and common config words (`localhost`, `production`,
  ...) are not guarded, to avoid false positives.
- **Pre-commit guard** -- `scaffold hooks install` writes (or composes into) the
  repo's `pre-commit` hook. An existing hook is kept and the Scaffold block runs
  first; re-installing updates the block in place; `uninstall` removes only
  that block. It scans staged **added lines** against `.env.scaffold` values and
  refuses to commit `.env.scaffold`. It **fails closed**: if `.env.scaffold` exists
  but the CLI cannot run, the commit is blocked. Output states only the reason class.

Limits (be honest): the guard only knows values you have pulled into
`.env.scaffold`; users who only use `scaffold run` have no local source to match.
It matches exact values (and their JSON-escaped form), not encodings (base64,
split strings). `git commit --no-verify` bypasses any hook. A `bash` command that
*reads* `.env.scaffold` and writes it elsewhere at runtime is not detected.

## Dashboard

- **Team -> Create invite** shows the one-line *Connect your client* command.
- **Overview** shows it again right after a teammate redeems an invite.
- **Environment** (owner/admin): grant to user / role / group / all with expiry,
  access-request queue (approve with optional expiry / deny), groups, encryption
  key rotation, audit trail. Values are write-only and never rendered.
- **Guided setup** `/projects/:id/setup` (linked from project creation): project ->
  repo -> variables -> grants -> invites + per-teammate connect command.
- `/cli-auth` is the browser leg of `scaffold join`.

## Clean-machine verification

`cd engine && python -m tests.test_prompt5_e2e` boots a real engine and runs the real
CLI with a fresh HOME/config and new git repos (see the harness docstring).
