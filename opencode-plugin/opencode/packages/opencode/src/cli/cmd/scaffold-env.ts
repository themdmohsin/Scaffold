/**
 * Prompt 5 - one-step onboarding + secure environment transfer.
 *
 *   scaffold join <invite-link-or-code>   browser-assisted sign-in, PAT in the OS
 *                                         credential store, secret-free binding
 *   scaffold env status|pull|template|request <KEY>
 *   scaffold run -- <cmd>                 inject granted vars into ONE child
 *                                         process; no file is written
 *   scaffold hooks install|uninstall|scan   local secret guard for git commits
 *
 * Secret rules enforced here:
 *  - values only ever travel engine -> this process (HTTPS, or loopback) and
 *    then to `.env.scaffold` (0600, git-ignored) or a child's environment;
 *  - values are never logged, printed, put in error messages, or sent back;
 *  - the PAT is never printed and never written to `.scaffold/project.json`.
 */

import type { Argv } from "yargs"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import http from "node:http"
import crypto from "node:crypto"
import { spawn, spawnSync } from "node:child_process"
import { cmd } from "./cmd"
import { UI } from "../ui"
import {
  configDir,
  isUuid,
  normalizeEngineUrl,
  readBinding,
  tokenFor,
  writeBinding,
  SCAFFOLD_DIR,
  BINDING_FILE,
} from "@opencode-ai/core/scaffold/binding"
import { storeToken } from "@opencode-ai/core/scaffold/credstore"
import {
  ENV_FILE,
  ensureGitignored,
  formatDotenvValue,
  installPreCommitHook,
  scanStaged,
  uninstallPreCommitHook,
} from "@opencode-ai/core/scaffold/guard"

const JOIN_TIMEOUT_MS = 10 * 60 * 1000

function fail(message: string): never {
  UI.error(message)
  process.exit(1)
}

// ---------------------------------------------------------------------------
// Shared: binding + engine access
// ---------------------------------------------------------------------------

/** Walk up from `start` to the directory that holds `.scaffold/project.json`. */
export function findBindingDir(start: string): string | null {
  let dir = path.resolve(start)
  for (;;) {
    if (fs.existsSync(path.join(dir, SCAFFOLD_DIR, BINDING_FILE))) return dir
    const parent = path.dirname(dir)
    if (parent === dir) return null
    dir = parent
  }
}

/** Remote secret retrieval requires HTTPS; loopback is allowed for local dev. */
export function isSecureEngine(url: string): boolean {
  try {
    const u = new URL(url)
    if (u.protocol === "https:") return true
    if (process.env.SCAFFOLD_ALLOW_INSECURE_ENGINE === "1") return true
    return ["localhost", "127.0.0.1", "[::1]", "::1"].includes(u.hostname)
  } catch {
    return false
  }
}

type Ctx = { dir: string; engine: string; project: string; token: string }

function context(directory?: string): Ctx {
  const dir = findBindingDir(directory || process.cwd())
  if (!dir) fail("No .scaffold/project.json here - run `scaffold join <invite>` (or `scaffold init`) first.")
  const binding = readBinding(dir)
  if (!binding) fail("Invalid .scaffold/project.json.")
  const engine = normalizeEngineUrl(process.env.SCAFFOLD_ENGINE_URL) ?? binding.engine_url
  const projectEnv = process.env.SCAFFOLD_PROJECT_ID?.trim()
  const project = projectEnv && isUuid(projectEnv) ? projectEnv : binding.project_id
  const token = tokenFor(engine)
  if (!token) fail("No Scaffold credential for this engine - run `scaffold join <invite>` (or set SCAFFOLD_TOKEN).")
  if (!isSecureEngine(engine)) {
    fail("Refusing to send credentials over plain HTTP. Use an https:// engine URL (loopback is allowed).")
  }
  return { dir, engine, project, token }
}

/** One authenticated call. Error text is the engine's `detail` only - never a body dump. */
async function api(ctx: Ctx, method: string, route: string, body?: unknown): Promise<any> {
  let response: Response
  try {
    response = await fetch(`${ctx.engine}${route}`, {
      method,
      headers: {
        Authorization: `Bearer ${ctx.token}`,
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(30_000),
    })
  } catch {
    fail(`Could not reach the Scaffold engine at ${ctx.engine}.`)
  }
  const text = await response.text()
  let json: any = null
  try {
    json = text ? JSON.parse(text) : null
  } catch {
    json = null
  }
  if (!response.ok) {
    const detail = typeof json?.detail === "string" ? json.detail.slice(0, 200) : response.statusText
    const hint = response.status === 401 ? " (token rejected - run `scaffold join` again)" : ""
    fail(`Scaffold engine answered ${response.status}: ${detail}${hint}`)
  }
  return json
}

const envRoute = (ctx: Ctx, tail: string) => `/projects/${ctx.project}/environment${tail}`

// ---------------------------------------------------------------------------
// scaffold env
// ---------------------------------------------------------------------------

type EnvArgs = { action: string; key?: string; note?: string; output?: string; directory?: string }

export const EnvCommand = cmd<any, any>({
  command: "env <action> [key]",
  describe: "secure project environment: status | pull | template | request <KEY>",
  builder: (yargs: Argv) =>
    yargs
      .positional("action", { choices: ["status", "pull", "template", "request"], type: "string", demandOption: true })
      .positional("key", { describe: "variable name (request)", type: "string" })
      .option("note", { describe: "why you need it (request)", type: "string" })
      .option("output", { describe: "write the template to this file instead of stdout", type: "string" })
      .option("directory", { describe: "repo directory (default: current directory)", type: "string" }),
  handler: async (raw) => {
    const args = raw as unknown as EnvArgs
    const ctx = context(args.directory)
    if (args.action === "status") return envStatus(ctx)
    if (args.action === "pull") return envPull(ctx)
    if (args.action === "template") return envTemplate(ctx, args.output)
    if (args.action === "request") return envRequest(ctx, args.key, args.note)
  },
})

/** Data output goes to stdout (UI.* prints to stderr) so it can be piped. */
const out = (line: string) => void process.stdout.write(line + "\n")

async function envStatus(ctx: Ctx) {
  const data = await api(ctx, "GET", envRoute(ctx, "/my-access"))
  const rows: any[] = Array.isArray(data?.variables) ? data.variables : []
  if (!rows.length) {
    out("No environment variables are defined for this project yet.")
    return
  }
  const width = Math.max(...rows.map((r) => String(r.key).length)) + 2
  for (const row of rows) {
    let state = "not granted"
    if (row.authorized) {
      state = "granted"
      if (row.expires_at) state += ` (expires ${row.expires_at})`
    } else if (row.request_status === "pending") state = "requested"
    else if (row.configured === false) state = "not granted (no value set yet)"
    out(`${String(row.key).padEnd(width)}${state}`)
  }
  out("")
  out(`${data.authorized_count ?? 0}/${rows.length} granted. Metadata only - no values are shown.`)
  if (rows.some((r) => !r.authorized && r.request_status !== "pending")) {
    out("Need one? `scaffold env request <KEY>`")
  }
}

async function envPull(ctx: Ctx) {
  const data = await api(ctx, "POST", envRoute(ctx, "/pull"), {})
  const values: { key: string; value: string }[] = Array.isArray(data?.values) ? data.values : []
  const file = path.join(ctx.dir, ENV_FILE)
  if (isTracked(ctx.dir, ENV_FILE)) {
    fail(`${ENV_FILE} is tracked by git. Run \`git rm --cached ${ENV_FILE}\` first; not writing secrets into a tracked file.`)
  }
  const ignoredChanged = ensureGitignored(ctx.dir)
  const header =
    "# Scaffold - pulled by `scaffold env pull`. Contains secrets: NEVER commit.\n" +
    `# Project: ${String(data?.project_name ?? ctx.project).replace(/[\r\n]+/g, " ")}\n`
  const body = values.map((v) => `${v.key}=${formatDotenvValue(String(v.value))}`).join("\n")
  const tmp = `${file}.${process.pid}.tmp`
  fs.writeFileSync(tmp, header + body + (body ? "\n" : ""), { mode: 0o600 })
  fs.renameSync(tmp, file)
  try {
    fs.chmodSync(file, 0o600)
  } catch {
    // POSIX only
  }
  UI.println(`- Wrote ${values.length} variable(s) to ${ENV_FILE} (permissions restricted).`)
  if (ignoredChanged) UI.println(`- Added ${ENV_FILE} to .gitignore.`)
  UI.println("- Only variables you are granted were included.")
  UI.println("Tip: `scaffold run -- <command>` injects them without writing any file.")
}

function isTracked(dir: string, file: string): boolean {
  const r = spawnSync("git", ["ls-files", "--error-unmatch", "--", file], { cwd: dir, timeout: 5000 })
  return r.status === 0
}

async function envTemplate(ctx: Ctx, output?: string) {
  const data = await api(ctx, "GET", envRoute(ctx, "/template"))
  const content = String(data?.content ?? "")
  if (output) {
    fs.writeFileSync(path.resolve(ctx.dir, output), content.endsWith("\n") ? content : content + "\n")
    UI.println(`- Wrote template (names only) to ${output}`)
    return
  }
  process.stdout.write(content.endsWith("\n") ? content : content + "\n")
}

async function envRequest(ctx: Ctx, key?: string, note?: string) {
  if (!key) fail("usage: scaffold env request <KEY>")
  const data = await api(ctx, "POST", envRoute(ctx, "/requests"), { key, note })
  UI.println(`- Access requested for ${key} (status: ${data?.status ?? "pending"}). The project owner will be asked.`)
  UI.println("  Check progress with `scaffold env status`.")
}

// ---------------------------------------------------------------------------
// scaffold run -- <cmd>   (dispatched from index.ts BEFORE yargs/middleware so
// the child never inherits the fork's AGENT/OPENCODE markers)
// ---------------------------------------------------------------------------

export async function runWithEnv(argv: string[]): Promise<number> {
  if (!argv.length) {
    UI.error("usage: scaffold run -- <command> [args...]")
    return 2
  }
  const ctx = context()
  const data = await api(ctx, "POST", envRoute(ctx, "/pull"), {})
  const values: { key: string; value: string }[] = Array.isArray(data?.values) ? data.values : []

  const childEnv: NodeJS.ProcessEnv = { ...process.env }
  delete childEnv.SCAFFOLD_TOKEN // the child has no need for the Scaffold credential
  for (const v of values) childEnv[v.key] = String(v.value)
  // Do not keep values in this process longer than needed.
  values.length = 0

  return new Promise<number>((resolve) => {
    const [command, ...rest] = argv
    // Windows: real executables are spawned directly (arguments arrive intact);
    // only .cmd/.bat shims (npm, pnpm, ...) need a shell, with cmd-safe quoting.
    const win = process.platform === "win32"
    const resolved = win ? resolveWindowsCommand(command, childEnv) : command
    const shim = win && /\.(cmd|bat)$/i.test(resolved)
    const child = spawn(shim ? quoteWin(resolved) : resolved, shim ? rest.map(quoteWin) : rest, {
      env: childEnv,
      stdio: "inherit",
      shell: shim,
    })
    const forward = (signal: NodeJS.Signals) => () => {
      try {
        child.kill(signal)
      } catch {
        // already gone
      }
    }
    process.on("SIGINT", forward("SIGINT"))
    process.on("SIGTERM", forward("SIGTERM"))
    child.on("error", () => {
      UI.error(`Could not start: ${command}`)
      resolve(127)
    })
    child.on("exit", (code, signal) => {
      for (const k of Object.keys(childEnv)) delete childEnv[k]
      if (signal) return resolve(128 + (os.constants.signals[signal] ?? 0))
      resolve(code ?? 1)
    })
  })
}

/** PATH x PATHEXT lookup (what cmd.exe would do) so .exe files can be spawned without a shell. */
function resolveWindowsCommand(command: string, env: NodeJS.ProcessEnv): string {
  const exts = (env.PATHEXT || ".COM;.EXE;.BAT;.CMD").split(";").filter(Boolean)
  const hasExt = path.extname(command) !== ""
  const dirs = path.isAbsolute(command) || /[\\/]/.test(command) ? [""] : (env.PATH || env.Path || "").split(";").filter(Boolean)
  for (const dir of dirs) {
    const base = dir ? path.join(dir, command) : command
    for (const candidate of hasExt ? [base] : exts.map((e) => base + e)) {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate
    }
  }
  return command
}

function quoteWin(arg: string): string {
  if (arg && !/[\s"&|<>^()]/.test(arg)) return arg
  return `"${arg.replace(/"/g, '\\"')}"`
}

// ---------------------------------------------------------------------------
// scaffold join
// ---------------------------------------------------------------------------

export type ParsedInvite = { code: string; engine?: string; dashboard?: string }

const CODE_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.\d+\.[0-9a-f]+$/i

/** Accept `<code>` or a link carrying it (`/join/<code>` or `?code=`; optional `engine=`). Pure. */
export function parseInvite(input: string): ParsedInvite | null {
  const raw = (input || "").trim()
  if (CODE_RE.test(raw)) return { code: raw }
  try {
    const url = new URL(raw)
    const fromPath = url.pathname.split("/").filter(Boolean).pop()
    const candidate = url.searchParams.get("code") || fromPath || ""
    if (!CODE_RE.test(candidate)) return null
    const engine = normalizeEngineUrl(url.searchParams.get("engine")) ?? undefined
    return { code: candidate, engine, dashboard: url.origin }
  } catch {
    return null
  }
}

type JoinArgs = {
  invite: string
  engine?: string
  directory?: string
  clone?: boolean
  force?: boolean
  browser?: boolean
}

export const JoinCommand = cmd<any, any>({
  command: "join <invite>",
  describe: "join a Scaffold project from an invite link/code (sign in, bind this repo, store credentials)",
  builder: (yargs: Argv) =>
    yargs
      .positional("invite", { describe: "invite link or code", type: "string", demandOption: true })
      .option("engine", { describe: "engine URL (default: from the link, $SCAFFOLD_ENGINE_URL)", type: "string" })
      .option("directory", { describe: "repo directory (default: current directory)", type: "string" })
      .option("clone", { describe: "clone the project's GitHub repo first and bind the clone", type: "boolean", default: false })
      .option("force", { describe: "overwrite an existing binding for another project", type: "boolean", default: false })
      .option("browser", { describe: "open the sign-in page in your browser (use --no-browser to print the URL instead)", type: "boolean", default: true }),
  handler: async (raw) => {
    const args = raw as unknown as JoinArgs
    const invite = parseInvite(args.invite)
    if (!invite) fail("That does not look like a Scaffold invite link or code.")

    let directory = path.resolve(args.directory || process.cwd())
    const existing = readBinding(directory)
    const engine =
      normalizeEngineUrl(args.engine) ??
      invite.engine ??
      normalizeEngineUrl(process.env.SCAFFOLD_ENGINE_URL) ??
      existing?.engine_url
    if (!engine) fail("No engine URL: use the full invite link, pass --engine, or set SCAFFOLD_ENGINE_URL.")
    if (!isSecureEngine(engine)) fail("Refusing to sign in over plain HTTP. Use an https:// engine URL (loopback is allowed).")

    // 1. Value-free invite preview (unauthenticated, before any sign-in).
    const preview = await fetchJson(`${engine}/invites/${encodeURIComponent(invite.code)}`)
    if (!preview || preview.valid !== true) fail("This invite is invalid, expired, revoked, or fully used.")
    const projectId = String(preview.project_id)
    if (!isUuid(projectId)) fail("The engine returned an unexpected invite preview.")
    const dashboard = normalizeEngineUrl(preview.dashboard_url) ?? invite.dashboard
    if (!dashboard) fail("The engine has no dashboard URL configured (SCAFFOLD_DASHBOARD_URL); cannot sign in.")

    if (existing && existing.project_id !== projectId && !args.force) {
      fail(`This repo is already bound to another project (${existing.project_id}). Re-run with --force to rebind.`)
    }

    // 2. Optional clone - ONLY when explicitly requested.
    if (args.clone) {
      const repo = typeof preview.github_repo === "string" ? preview.github_repo.trim() : ""
      if (!/^[\w.-]+\/[\w.-]+$/.test(repo)) fail("This project has no valid GitHub repo to clone.")
      const target = path.join(directory, repo.split("/")[1])
      if (fs.existsSync(target)) fail(`${target} already exists; not cloning over it.`)
      UI.println(`Cloning https://github.com/${repo}.git ...`)
      const result = spawnSync("git", ["clone", `https://github.com/${repo}.git`, target], { stdio: "inherit" })
      if (result.status !== 0) fail("git clone failed.")
      directory = target
    }

    // 3. Device handshake: loopback listener + one-time device code.
    const state = crypto.randomBytes(24).toString("hex")
    const listener = await listenForToken(state, new URL(dashboard).origin)
    const started = await fetchJson(`${engine}/auth/cli/device-start`, {
      method: "POST",
      body: { project_id: projectId, device_label: os.hostname().slice(0, 60) },
    })
    if (!started?.device_code) {
      listener.close()
      fail("Could not start the sign-in handshake with the engine.")
    }
    const fragment = new URLSearchParams({
      device_code: started.device_code,
      user_code: started.user_code,
      port: String(listener.port),
      state,
      invite: invite.code,
      engine,
    }).toString()
    // Fragment: never sent to the dashboard host or its logs.
    const signInUrl = `${dashboard}/cli-auth#${fragment}`

    UI.println(`Joining "${String(preview.project_name ?? projectId).slice(0, 80)}".`)
    UI.println(`Confirmation code: ${started.user_code}  (the browser page shows the same code)`)
    if (args.browser === false || !openBrowser(signInUrl)) {
      UI.println("Open this URL in your browser to sign in and approve:")
      UI.println(`  ${signInUrl}`)
    } else {
      UI.println("Opened your browser to sign in. Waiting for approval...")
    }

    // 4. Receive the PAT from the approving dashboard page (loopback only).
    const token = await listener.token
    if (!token) fail("Timed out or the sign-in was not approved. Run `scaffold join` again.")

    // 5. Verify before storing anything.
    const me = await fetchJson(`${engine}/auth/me`, { token })
    if (!me) fail("The engine did not accept the new credential; nothing was stored.")

    const stored = storeToken(configDir(), engine, token)
    const file = writeBinding(directory, {
      project_id: projectId,
      engine_url: engine,
      dashboard_url: dashboard,
      project_name: typeof preview.project_name === "string" ? preview.project_name : null,
      enforce_contracts: existing ? existing.enforce_contracts : true,
    })
    const ignoredChanged = ensureGitignored(directory)

    UI.println("")
    UI.println(`- Signed in. Credential stored in: ${stored.store === "file" ? `restricted file (${stored.location})` : stored.store}`)
    UI.println(`- Wrote ${file} (secret-free; safe to commit)`)
    if (ignoredChanged) UI.println(`- Added ${ENV_FILE} to .gitignore`)
    UI.println("")
    UI.println("Next:")
    UI.println(`  cd ${directory}`)
    UI.println("  scaffold env status          # what you can access")
    UI.println("  scaffold env pull            # writes .env.scaffold (git-ignored)")
    UI.println("  scaffold run -- <command>    # or inject variables without any file")
    UI.println("  scaffold hooks install       # block commits that contain secret values")
  },
})

async function fetchJson(
  url: string,
  options: { method?: string; body?: unknown; token?: string } = {},
): Promise<any | null> {
  try {
    const response = await fetch(url, {
      method: options.method ?? "GET",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
      },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: AbortSignal.timeout(20_000),
    })
    if (!response.ok) return null
    return await response.json()
  } catch {
    return null
  }
}

/**
 * Loopback listener (127.0.0.1, random port, one request). Accepts exactly one
 * POST /callback whose `state` matches AND whose Origin is the dashboard's.
 */
async function listenForToken(state: string, allowedOrigin: string) {
  let settle: (token: string | null) => void = () => {}
  const token = new Promise<string | null>((resolve) => (settle = resolve))
  const server = http.createServer((req, res) => {
    const origin = String(req.headers.origin || "")
    const cors = {
      "Access-Control-Allow-Origin": origin === allowedOrigin ? origin : "null",
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Access-Control-Max-Age": "60",
      Vary: "Origin",
    }
    if (req.method === "OPTIONS") {
      res.writeHead(204, cors).end()
      return
    }
    if (req.method !== "POST" || req.url !== "/callback") {
      res.writeHead(404, cors).end()
      return
    }
    // Browsers always send Origin on this cross-origin POST; non-browser
    // callers (the test harness) may omit it. A WRONG origin is refused.
    if (origin && origin !== allowedOrigin) {
      res.writeHead(403, cors).end()
      return
    }
    let body = ""
    req.on("data", (chunk) => {
      body += chunk
      if (body.length > 8192) req.destroy()
    })
    req.on("end", () => {
      try {
        const parsed = JSON.parse(body)
        const a = Buffer.from(String(parsed.state ?? ""))
        const b = Buffer.from(state)
        const okState = a.length === b.length && crypto.timingSafeEqual(a, b)
        const value = typeof parsed.token === "string" ? parsed.token.trim() : ""
        if (!okState || !value.startsWith("scaffold_")) {
          res.writeHead(400, cors).end()
          return
        }
        res.writeHead(204, cors).end()
        settle(value)
      } catch {
        res.writeHead(400, cors).end()
      }
    })
  })
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve))
  const port = (server.address() as { port: number }).port
  const timer = setTimeout(() => settle(null), JOIN_TIMEOUT_MS)
  const close = () => {
    clearTimeout(timer)
    server.close()
    server.closeAllConnections?.()
  }
  void token.then(close)
  return { port, token, close }
}

function openBrowser(url: string): boolean {
  try {
    const opts = { stdio: "ignore" as const, timeout: 10000 }
    if (process.platform === "win32") {
      return spawnSync("powershell", ["-NoProfile", "-Command", `Start-Process '${url.replace(/'/g, "''")}'`], opts).status === 0
    }
    return spawnSync(process.platform === "darwin" ? "open" : "xdg-open", [url], opts).status === 0
  } catch {
    return false
  }
}

// ---------------------------------------------------------------------------
// scaffold hooks
// ---------------------------------------------------------------------------

type HooksArgs = { action: string; staged?: boolean; directory?: string }

export const HooksCommand = cmd<any, any>({
  command: "hooks <action>",
  describe: "local secret guard for git: install | uninstall | scan --staged",
  builder: (yargs: Argv) =>
    yargs
      .positional("action", { choices: ["install", "uninstall", "scan"], type: "string", demandOption: true })
      .option("staged", { describe: "scan staged changes (scan)", type: "boolean", default: false })
      .option("directory", { describe: "repo directory", type: "string" }),
  handler: async (raw) => {
    const args = raw as unknown as HooksArgs
    const dir = path.resolve(args.directory || process.cwd())
    if (args.action === "install") {
      try {
        const result = installPreCommitHook(dir, process.env.SCAFFOLD_HOOK_COMMAND?.trim() || "scaffold")
        const ignored = ensureGitignored(dir)
        UI.println(`- pre-commit guard ${result.action}: ${result.file}`)
        if (result.action === "composed") UI.println("  Your existing hook was kept; the Scaffold check runs first.")
        if (ignored) UI.println(`- Added ${ENV_FILE} to .gitignore`)
        UI.println("  Scans staged changes locally against your .env.scaffold values. Nothing is uploaded.")
      } catch (error) {
        fail(`Could not install the hook: ${error instanceof Error ? error.message : "unknown error"}`)
      }
      return
    }
    if (args.action === "uninstall") {
      try {
        UI.println(`- pre-commit guard ${uninstallPreCommitHook(dir).action}`)
      } catch (error) {
        fail(`Could not remove the hook: ${error instanceof Error ? error.message : "unknown error"}`)
      }
      return
    }
    // scan
    const result = scanStaged(dir)
    if (!result.blocked) return
    const why =
      result.reason === "env-file"
        ? `${ENV_FILE} is staged - it must never be committed.`
        : result.reason === "secret"
          ? "staged changes contain a protected environment value."
          : "the scanner could not inspect the staged changes (failing closed)."
    UI.error(`Scaffold blocked this commit: ${why}`)
    process.exit(1)
  },
})
