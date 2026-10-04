/**
 * Prompt 5 client-side verification: local secret guard, pre-commit hook,
 * credential store, invite parsing. No engine, no network, no real secrets.
 *
 *   cd opencode-plugin && bun tests/verify_prompt5.ts
 *
 * Every "secret" is a per-run random sentinel; it is only ever written to
 * temp dirs under os.tmpdir() that are deleted at the end.
 */

import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import crypto from "node:crypto"
import { spawnSync } from "node:child_process"

const core = new URL("../opencode/packages/core/src/scaffold/", import.meta.url)
const guard = await import(new URL("guard.ts", core).href)
const cred = await import(new URL("credstore.ts", core).href)

let pass = 0
let fail = 0
function check(name: string, cond: boolean, extra = "") {
  if (cond) pass++
  else fail++
  console.log(`  ${cond ? "PASS" : "FAIL"}  ${name}${!cond && extra ? `  [${extra}]` : ""}`)
}

const SECRET = `sk-p5-${crypto.randomBytes(12).toString("hex")}`
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "scaffold-p5-"))
const cleanup = () => fs.rmSync(tmp, { recursive: true, force: true })

function git(dir: string, ...args: string[]) {
  return spawnSync("git", args, { cwd: dir, encoding: "utf8" })
}
function newRepo(name: string) {
  const dir = path.join(tmp, name)
  fs.mkdirSync(dir, { recursive: true })
  git(dir, "init", "-q")
  git(dir, "config", "user.email", "t@example.com")
  git(dir, "config", "user.name", "t")
  git(dir, "config", "core.autocrlf", "false")
  return dir
}

console.log("\n== dotenv parse / format ==")
{
  const parsed = guard.parseDotenv(`# c\nA=1\nexport B="x y"\nC='q'\nD="a\\nb"\n`)
  check("parses plain, export, quoted, escaped", parsed.A === "1" && parsed.B === "x y" && parsed.C === "q" && parsed.D === "a\nb")
  const round = guard.parseDotenv(`K=${guard.formatDotenvValue('we ird"va\\lue\nz')}`)
  check("format -> parse round-trips awkward values", round.K === 'we ird"va\\lue\nz')
  check("plain values are not quoted", guard.formatDotenvValue("abc-123") === "abc-123")
}

console.log("\n== guardable values / matcher ==")
{
  check("short values are not guarded", !guard.isGuardableValue("abc"))
  check("benign config words are not guarded", !guard.isGuardableValue("localhost") && !guard.isGuardableValue("production"))
  check("short numeric (port) is not guarded", !guard.isGuardableValue("5432"))
  check("a real-looking secret is guarded", guard.isGuardableValue(SECRET))
  check("matcher finds the value", guard.containsSecret(`const k = "${SECRET}"`, [SECRET]))
  check("matcher finds the JSON-escaped rendering", guard.containsSecret(JSON.stringify({ a: `${SECRET}"q\\z` }), [`${SECRET}"q\\z`]))
  check("matcher ignores unrelated text", !guard.containsSecret("process.env.API_KEY", [SECRET]))
  check("no values -> never matches", !guard.containsSecret(SECRET, []))
}

console.log("\n== tool.execute.before decision ==")
{
  const repo = newRepo("guard")
  fs.writeFileSync(path.join(repo, ".env.scaffold"), `API_KEY=${SECRET}\nPORT=5432\n`)
  fs.writeFileSync(path.join(repo, ".gitignore"), ".env.scaffold\nlocal-notes.txt\n")
  const block = (tool: string, args: any) => guard.shouldBlockToolCall(repo, tool, args)

  check("write of a secret into a tracked file BLOCKS", block("write", { filePath: path.join(repo, "src/config.ts"), content: `export const k = "${SECRET}"` }))
  check("edit newString with the secret BLOCKS", block("edit", { filePath: path.join(repo, "a.ts"), newString: `x = '${SECRET}'` }))
  check("apply_patch containing the secret BLOCKS", block("apply_patch", { patchText: `+k=${SECRET}` }))
  check("bash command with the literal secret BLOCKS", block("bash", { command: `echo ${SECRET} > config.txt` }))
  check("same content WITHOUT the secret passes", !block("write", { filePath: path.join(repo, "src/config.ts"), content: "export const k = process.env.API_KEY" }))
  check(".env.scaffold itself may hold the value (env pull keeps working)", !block("write", { filePath: path.join(repo, ".env.scaffold"), content: `API_KEY=${SECRET}` }))
  check("a git-ignored file is not tracked content -> allowed", !block("write", { filePath: path.join(repo, "local-notes.txt"), content: SECRET }))
  check("read-only tools are never blocked", !block("read", { filePath: "x", content: SECRET }))
  check("no .env.scaffold -> nothing to compare -> pass", !guard.shouldBlockToolCall(newRepo("empty"), "write", { filePath: "a", content: SECRET }))

  let threw = ""
  try {
    throw new Error(guard.BLOCK_MESSAGE)
  } catch (e: any) {
    threw = e.message
  }
  check("block message starts with the plugin's rethrow prefix", threw.startsWith("Scaffold blocked this write"))
  check("block message reveals neither the secret nor a key name", !threw.includes(SECRET) && !threw.includes("API_KEY"))
}

console.log("\n== .gitignore ==")
{
  const repo = newRepo("ignore")
  check("adds .env.scaffold when missing", guard.ensureGitignored(repo) === true)
  check("idempotent", guard.ensureGitignored(repo) === false)
  const text = fs.readFileSync(path.join(repo, ".gitignore"), "utf8")
  check("entry present exactly once", text.split(/\r?\n/).filter((l) => l === ".env.scaffold").length === 1)
}

console.log("\n== pre-commit hook (real git commits) ==")
{
  const repo = newRepo("hook")
  const index = new URL("../opencode/packages/opencode/src/index.ts", import.meta.url)
  const indexPath = decodeURIComponent(index.pathname.replace(/^\/([A-Za-z]:)/, "$1"))
  const command = `bun run "${indexPath.replace(/\\/g, "/")}"`

  // a user's pre-existing hook must survive
  const hooksDir = path.join(repo, ".git", "hooks")
  fs.mkdirSync(hooksDir, { recursive: true })
  const userHook = path.join(hooksDir, "pre-commit")
  fs.writeFileSync(userHook, `#!/bin/sh\necho USER_HOOK_RAN > "$(git rev-parse --show-toplevel)/user-hook.marker"\n`, { mode: 0o755 })

  const first = guard.installPreCommitHook(repo, command)
  check("existing user hook is composed, not replaced", first.action === "composed")
  const body = fs.readFileSync(userHook, "utf8")
  check("user hook content preserved", body.includes("USER_HOOK_RAN"))
  check("install is idempotent (updated in place, one block)", guard.installPreCommitHook(repo, command).action !== "composed" && (fs.readFileSync(userHook, "utf8").match(/scaffold secret guard >>>/g) ?? []).length === 1)

  fs.writeFileSync(path.join(repo, ".env.scaffold"), `API_KEY=${SECRET}\n`)
  fs.writeFileSync(path.join(repo, ".gitignore"), ".env.scaffold\n")
  fs.writeFileSync(path.join(repo, "clean.txt"), "hello\n")
  git(repo, "add", "-A")
  const ok = git(repo, "commit", "-q", "-m", "clean commit")
  check("clean commit succeeds", ok.status === 0, (ok.stderr || "").slice(0, 200))
  check("user's own hook still ran", fs.existsSync(path.join(repo, "user-hook.marker")))

  fs.writeFileSync(path.join(repo, "leak.ts"), `const k = "${SECRET}"\n`)
  git(repo, "add", "leak.ts")
  const bad = git(repo, "commit", "-q", "-m", "leak")
  check("commit containing the secret is BLOCKED", bad.status !== 0)
  const out = (bad.stdout || "") + (bad.stderr || "")
  check("hook output never contains the secret value", !out.includes(SECRET))
  check("hook output never names the variable", !out.includes("API_KEY"))
  check("hook output says why, safely", /blocked this commit/i.test(out), out.slice(0, 200))
  git(repo, "reset", "-q", "leak.ts")
  fs.rmSync(path.join(repo, "leak.ts"))

  // force-staging .env.scaffold is refused too
  git(repo, "add", "-f", ".env.scaffold")
  const envStaged = git(repo, "commit", "-q", "-m", "env")
  check("staging .env.scaffold itself is BLOCKED", envStaged.status !== 0)
  git(repo, "reset", "-q", ".env.scaffold")

  // fail closed: scanner unavailable while .env.scaffold exists
  guard.installPreCommitHook(repo, "scaffold-does-not-exist-xyz")
  fs.writeFileSync(path.join(repo, "more.txt"), "x\n")
  git(repo, "add", "more.txt")
  const closed = git(repo, "commit", "-q", "-m", "more")
  check("scanner unavailable -> commit blocked (fails closed)", closed.status !== 0)

  const removed = guard.uninstallPreCommitHook(repo)
  check("uninstall removes only the Scaffold block", removed.action === "removed" && fs.readFileSync(userHook, "utf8").includes("USER_HOOK_RAN") && !fs.readFileSync(userHook, "utf8").includes("scaffold secret guard"))
  const direct = guard.scanStaged(repo)
  check("scanStaged API agrees on a clean index", direct.blocked === false, JSON.stringify(direct))
}

console.log("\n== credential store ==")
{
  const dir = path.join(tmp, "cfg")
  const token = `scaffold_${crypto.randomBytes(16).toString("hex")}`
  const engine = "http://127.0.0.1:8000"
  const kind = cred.nativeStoreKind()
  console.log(`  (native store on this machine: ${kind ?? "none -> file fallback"})`)
  const stored = cred.storeToken(dir, engine, token)
  check("token stored", ["keychain", "libsecret", "dpapi", "file"].includes(stored.store), stored.store)
  const listing = fs.readdirSync(dir).map((f) => fs.readFileSync(path.join(dir, f), "utf8")).join("\n")
  if (stored.store === "dpapi") check("DPAPI store does NOT hold the plaintext token", !listing.includes(token))
  const back = stored.store === "file" ? JSON.parse(fs.readFileSync(path.join(dir, "credentials.json"), "utf8")).tokens[engine] : cred.readNative(dir, engine)
  check("token reads back identically", back === token)
  if (process.platform !== "win32") {
    const mode = fs.statSync(path.join(dir, "credentials.json")).mode & 0o777
    check("file fallback is chmod 600", mode === 0o600, mode.toString(8))
  }
  process.env.SCAFFOLD_CREDENTIAL_STORE = "file"
  const forced = cred.storeToken(path.join(tmp, "cfg2"), engine, token)
  check("SCAFFOLD_CREDENTIAL_STORE=file forces the fallback", forced.store === "file")
  delete process.env.SCAFFOLD_CREDENTIAL_STORE
}

cleanup()
console.log(`\n== RESULT: ${pass} passed, ${fail} failed ==`)
process.exit(fail ? 1 : 0)
