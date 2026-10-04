/**
 * Scaffold local secret guard (Prompt 5 §9-10).
 *
 * DETERMINISTIC and LOCAL. Secret VALUES never leave this process: the engine
 * is never asked to scan anything, and no function here logs, returns, or
 * throws a value, a key NAME, or surrounding text - a hit is only a boolean.
 *
 * Local secret source: `<repo>/.env.scaffold` (written by `scaffold env pull`).
 * `scaffold run` deliberately writes no file, so run-only users have no local
 * value source and the guard has nothing to compare (documented limitation).
 *
 * Node-only (no Effect / Flag imports) so it can be exercised by plain-Node
 * harnesses and shared by the plugin, the CLI and the pre-commit hook.
 */

import fs from "node:fs"
import path from "node:path"
import { spawnSync } from "node:child_process"

/** The one file that legitimately holds secret values on disk. */
export const ENV_FILE = ".env.scaffold"

export const BLOCK_MESSAGE =
  "Scaffold blocked this write because it appears to contain a protected environment secret. " +
  "Reference the variable by name (for example process.env.NAME) instead of writing its value."

const MIN_SECRET_LENGTH = 8
// Values that are real config but not worth guarding (false-positive control).
const BENIGN = new Set([
  "localhost",
  "127.0.0.1",
  "development",
  "production",
  "staging",
  "test",
  "testing",
  "true",
  "false",
  "undefined",
  "postgres",
  "password",
  "changeme",
])

/** Parse dotenv text into key -> value. Pure. Never throws. */
export function parseDotenv(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim()
    if (!line || line.startsWith("#")) continue
    const eq = line.indexOf("=")
    if (eq <= 0) continue
    const key = line.slice(0, eq).replace(/^export\s+/, "").trim()
    let value = line.slice(eq + 1).trim()
    if (
      value.length >= 2 &&
      ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'")))
    ) {
      const quote = value[0]
      value = value.slice(1, -1)
      if (quote === '"') value = value.replace(/\\n/g, "\n").replace(/\\"/g, '"').replace(/\\\\/g, "\\")
    }
    if (key) out[key] = value
  }
  return out
}

/** Format one value for `.env.scaffold` (quotes only when needed). Pure. */
export function formatDotenvValue(value: string): string {
  if (/^[A-Za-z0-9_@%+=:,./-]*$/.test(value)) return value
  return '"' + value.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n") + '"'
}

/** Only values long/distinct enough to match without false positives. */
export function isGuardableValue(value: string): boolean {
  if (typeof value !== "string") return false
  if (value.length < MIN_SECRET_LENGTH) return false
  if (BENIGN.has(value.toLowerCase())) return false
  if (/^\d+$/.test(value) && value.length < 12) return false // ports, ids, years
  return true
}

/** Guardable secret values from the repo's `.env.scaffold`. Never throws. */
export function loadLocalSecretValues(repoDir: string): string[] {
  try {
    const file = path.join(repoDir, ENV_FILE)
    if (!fs.existsSync(file)) return []
    const values = Object.values(parseDotenv(fs.readFileSync(file, "utf8"))).filter(isGuardableValue)
    // Longest first so a long secret is found even if it contains a shorter one.
    return [...new Set(values)].sort((a, b) => b.length - a.length)
  } catch {
    return []
  }
}

/** True when `text` contains ANY guarded value. Boolean only - never which one. */
export function containsSecret(text: string, values: string[]): boolean {
  if (!text || !values.length) return false
  for (const value of values) {
    if (text.includes(value)) return true
    // JSON/shell-escaped renderings of the same value
    const escaped = JSON.stringify(value).slice(1, -1)
    if (escaped !== value && text.includes(escaped)) return true
  }
  return false
}

/** Is this path the protected env file itself (so `env pull` keeps working)? */
export function isEnvFile(file: string | undefined): boolean {
  if (!file) return false
  return path.basename(file) === ENV_FILE
}

/** `git check-ignore`: ignored paths are not tracked content. Fails closed (false). */
export function isGitIgnored(repoDir: string, file: string): boolean {
  try {
    const abs = path.isAbsolute(file) ? file : path.join(repoDir, file)
    const result = spawnSync("git", ["check-ignore", "-q", "--", abs], { cwd: repoDir, timeout: 5000 })
    return result.status === 0
  } catch {
    return false
  }
}

export type ScanTarget = { file?: string; text: string }

/** What a tool call is about to write. Mirrors the plugin's WRITE_TOOLS plus bash. */
export function scanTargets(tool: string, args: any): ScanTarget[] {
  if (!args || typeof args !== "object") return []
  const str = (v: unknown) => (typeof v === "string" ? v : "")
  if (tool === "write") return [{ file: str(args.filePath), text: str(args.content) }]
  if (tool === "edit") return [{ file: str(args.filePath), text: str(args.newString) }]
  if (tool === "multiedit" && Array.isArray(args.edits)) {
    return args.edits.map((e: any) => ({ file: str(args.filePath), text: str(e?.newString) }))
  }
  if (tool === "apply_patch") return [{ text: str(args.patchText) }]
  // A shell command can write a file with a literal value; no target is known.
  if (tool === "bash") return [{ text: str(args.command) }]
  return []
}

export const GUARDED_TOOLS = new Set(["write", "edit", "multiedit", "apply_patch", "bash"])

/**
 * The tool.execute.before decision. Returns true to BLOCK. Pure of side
 * effects except `git check-ignore`. `.env.scaffold` and git-ignored files are
 * not tracked content and are allowed.
 */
export function shouldBlockToolCall(repoDir: string, tool: string, args: any): boolean {
  if (!GUARDED_TOOLS.has(tool)) return false
  const values = loadLocalSecretValues(repoDir)
  if (!values.length) return false
  for (const target of scanTargets(tool, args)) {
    if (!containsSecret(target.text, values)) continue
    if (target.file) {
      if (isEnvFile(target.file)) continue
      if (isGitIgnored(repoDir, target.file)) continue
    }
    return true
  }
  return false
}

// ---------------------------------------------------------------------------
// .gitignore + pre-commit hook
// ---------------------------------------------------------------------------

/** Make sure `.env.scaffold` is git-ignored. Returns true when it changed the file. */
export function ensureGitignored(repoDir: string, entry: string = ENV_FILE): boolean {
  const file = path.join(repoDir, ".gitignore")
  const current = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : ""
  const lines = current.split(/\r?\n/).map((l) => l.trim())
  if (lines.includes(entry) || lines.includes("/" + entry)) return false
  const prefix = current && !current.endsWith("\n") ? "\n" : ""
  fs.writeFileSync(file, current + prefix + "# Scaffold - secret environment pulled by `scaffold env pull`\n" + entry + "\n")
  return true
}

export const HOOK_MARKER = "# >>> scaffold secret guard >>>"
const HOOK_END = "# <<< scaffold secret guard <<<"

function gitPath(repoDir: string, what: string): string | null {
  const result = spawnSync("git", ["rev-parse", "--git-path", what], { cwd: repoDir, encoding: "utf8", timeout: 5000 })
  if (result.status !== 0) return null
  const out = String(result.stdout).trim()
  return out ? path.resolve(repoDir, out) : null
}

/** The hook body. `command` is how the scaffold CLI is invoked from a hook. */
export function hookScript(command: string): string {
  return [
    HOOK_MARKER,
    "# Blocks commits whose staged changes contain a protected environment value.",
    "# Scanning is LOCAL: values never leave this machine. Fails closed when the",
    "# scaffold CLI is unavailable while .env.scaffold exists.",
    'SCAFFOLD_ROOT="$(git rev-parse --show-toplevel)"',
    'if [ -f "$SCAFFOLD_ROOT/.env.scaffold" ]; then',
    `  ${command} hooks scan --staged || {`,
    '    echo "scaffold: commit blocked (protected environment value staged, or scanner unavailable)." >&2',
    "    exit 1",
    "  }",
    "fi",
    HOOK_END,
    "",
  ].join("\n")
}

export type HookResult = { file: string; action: "created" | "composed" | "updated" | "unchanged" | "removed" | "absent" }

/**
 * Install (or refresh) the pre-commit guard WITHOUT destroying an existing
 * hook: a foreign hook is kept intact and the Scaffold block is appended.
 * Idempotent (the block is replaced in place by its markers).
 */
export function installPreCommitHook(repoDir: string, command = "scaffold"): HookResult {
  const hooksDir = gitPath(repoDir, "hooks")
  if (!hooksDir) throw new Error("not a git repository")
  fs.mkdirSync(hooksDir, { recursive: true })
  const file = path.join(hooksDir, "pre-commit")
  const block = hookScript(command)
  if (!fs.existsSync(file)) {
    fs.writeFileSync(file, "#!/bin/sh\n" + block, { mode: 0o755 })
    return { file, action: "created" }
  }
  const current = fs.readFileSync(file, "utf8")
  const start = current.indexOf(HOOK_MARKER)
  const end = current.indexOf(HOOK_END)
  if (start >= 0 && end > start) {
    const next = current.slice(0, start) + block + current.slice(end + HOOK_END.length).replace(/^\r?\n/, "")
    if (next === current) return { file, action: "unchanged" }
    fs.writeFileSync(file, next, { mode: 0o755 })
    return { file, action: "updated" }
  }
  // Foreign hook. If it ends in a bare `exit`, our block must run BEFORE it, so
  // insert after the shebang (or at top) rather than appending.
  const lines = current.split("\n")
  const insertAt = lines[0]?.startsWith("#!") ? 1 : 0
  lines.splice(insertAt, 0, block.trimEnd())
  fs.writeFileSync(file, lines.join("\n"), { mode: 0o755 })
  return { file, action: "composed" }
}

/** Remove only the Scaffold block; leave any user hook content. */
export function uninstallPreCommitHook(repoDir: string): HookResult {
  const hooksDir = gitPath(repoDir, "hooks")
  if (!hooksDir) throw new Error("not a git repository")
  const file = path.join(hooksDir, "pre-commit")
  if (!fs.existsSync(file)) return { file, action: "absent" }
  const current = fs.readFileSync(file, "utf8")
  const start = current.indexOf(HOOK_MARKER)
  const end = current.indexOf(HOOK_END)
  if (start < 0 || end < start) return { file, action: "unchanged" }
  const next = current.slice(0, start) + current.slice(end + HOOK_END.length).replace(/^\r?\n/, "")
  const remaining = next.replace(/^#!.*\r?\n?/, "").trim()
  if (!remaining) fs.rmSync(file)
  else fs.writeFileSync(file, next, { mode: 0o755 })
  return { file, action: "removed" }
}

export type StagedScan = { blocked: boolean; reason: "none" | "secret" | "env-file" | "error" }

/**
 * Scan what is staged (added lines only) against local secret values. Also
 * refuses to commit `.env.scaffold` itself. Fails closed on any git error.
 * Output is never more than the reason class - no key, value or line.
 */
export function scanStaged(repoDir: string): StagedScan {
  try {
    const names = spawnSync("git", ["diff", "--cached", "--name-only", "-z"], {
      cwd: repoDir,
      encoding: "utf8",
      timeout: 15000,
    })
    if (names.status !== 0) return { blocked: true, reason: "error" }
    const staged = String(names.stdout).split("\0").filter(Boolean)
    if (staged.some((f) => isEnvFile(f))) return { blocked: true, reason: "env-file" }
    const values = loadLocalSecretValues(repoDir)
    if (!values.length) return { blocked: false, reason: "none" }
    const diff = spawnSync("git", ["diff", "--cached", "-U0", "--no-color", "--no-ext-diff"], {
      cwd: repoDir,
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
      timeout: 60000,
    })
    if (diff.status !== 0) return { blocked: true, reason: "error" }
    const added = String(diff.stdout)
      .split("\n")
      .filter((l) => l.startsWith("+") && !l.startsWith("+++"))
      .join("\n")
    return containsSecret(added, values) ? { blocked: true, reason: "secret" } : { blocked: false, reason: "none" }
  } catch {
    return { blocked: true, reason: "error" }
  }
}
