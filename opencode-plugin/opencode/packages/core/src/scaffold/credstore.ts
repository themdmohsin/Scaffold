/**
 * Secure PAT storage for `scaffold join` (Prompt 5 §1).
 *
 *   macOS    login keychain via `security`              (argv carries the token
 *            for the duration of the call - the `security` CLI offers no stdin
 *            form; documented limitation, NOT TESTED on this machine)
 *   Linux    libsecret via `secret-tool` (token via stdin)   (NOT TESTED here)
 *   Windows  DPAPI (per-user, machine-bound) via PowerShell; ciphertext lives
 *            in <config>/credentials.dpapi.json. Token goes over stdin.
 *   fallback <config>/credentials.json, chmod 600   (always available)
 *
 * SCAFFOLD_CREDENTIAL_STORE=file forces the fallback (CI / tests / headless).
 * Nothing here ever prints or returns a token except `readSecureToken`, whose
 * only caller feeds it to an Authorization header.
 *
 * Node-only so it can be reused by binding.ts without new dependencies.
 */

import fs from "node:fs"
import path from "node:path"
import { spawnSync } from "node:child_process"

const SERVICE = "scaffold"
const DPAPI_FILE = "credentials.dpapi.json"

export type StoreKind = "keychain" | "libsecret" | "dpapi" | "file"

function forcedFile(): boolean {
  return (process.env.SCAFFOLD_CREDENTIAL_STORE || "").trim().toLowerCase() === "file"
}

function run(cmd: string, args: string[], input?: string) {
  return spawnSync(cmd, args, { input, encoding: "utf8", timeout: 20000, windowsHide: true })
}

function has(cmd: string): boolean {
  const probe = process.platform === "win32" ? run("where", [cmd]) : run("which", [cmd])
  return probe.status === 0
}

/** Which native store would be used on this machine (without touching it). */
export function nativeStoreKind(): StoreKind | null {
  if (forcedFile()) return null
  if (process.platform === "darwin" && has("security")) return "keychain"
  if (process.platform === "linux" && has("secret-tool")) return "libsecret"
  if (process.platform === "win32" && has("powershell")) return "dpapi"
  return null
}

const PS_PROTECT =
  "$s=[Console]::In.ReadToEnd().Trim(); ConvertTo-SecureString $s -AsPlainText -Force | ConvertFrom-SecureString"
const PS_UNPROTECT =
  "$b=[Console]::In.ReadToEnd().Trim(); $s=ConvertTo-SecureString $b; " +
  "[Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))"

function dpapiFile(configDir: string): string {
  return path.join(configDir, DPAPI_FILE)
}

/** Store a token natively. Returns the store used, or null when unavailable. */
export function storeNative(configDir: string, engineUrl: string, token: string): StoreKind | null {
  const kind = nativeStoreKind()
  try {
    if (kind === "keychain") {
      const r = run("security", ["add-generic-password", "-U", "-s", SERVICE, "-a", engineUrl, "-w", token])
      return r.status === 0 ? kind : null
    }
    if (kind === "libsecret") {
      const r = run("secret-tool", ["store", "--label=Scaffold PAT", "service", SERVICE, "engine", engineUrl], token)
      return r.status === 0 ? kind : null
    }
    if (kind === "dpapi") {
      const r = run("powershell", ["-NoProfile", "-NonInteractive", "-Command", PS_PROTECT], token)
      const blob = String(r.stdout || "").trim()
      if (r.status !== 0 || !blob) return null
      const file = dpapiFile(configDir)
      fs.mkdirSync(configDir, { recursive: true })
      const current = readDpapiRaw(file)
      current[engineUrl] = blob
      fs.writeFileSync(file, JSON.stringify({ version: 1, tokens: current }, null, 2) + "\n", { mode: 0o600 })
      return kind
    }
  } catch {
    return null
  }
  return null
}

function readDpapiRaw(file: string): Record<string, string> {
  try {
    const parsed = JSON.parse(fs.readFileSync(file, "utf8"))
    return parsed && typeof parsed.tokens === "object" && parsed.tokens ? parsed.tokens : {}
  } catch {
    return {}
  }
}

/** Read a natively-stored token ("" when none). Never throws. */
export function readNative(configDir: string, engineUrl: string): string {
  const kind = nativeStoreKind()
  try {
    if (kind === "keychain") {
      const r = run("security", ["find-generic-password", "-s", SERVICE, "-a", engineUrl, "-w"])
      return r.status === 0 ? String(r.stdout).trim() : ""
    }
    if (kind === "libsecret") {
      const r = run("secret-tool", ["lookup", "service", SERVICE, "engine", engineUrl])
      return r.status === 0 ? String(r.stdout).trim() : ""
    }
    if (kind === "dpapi") {
      const blob = readDpapiRaw(dpapiFile(configDir))[engineUrl]
      if (!blob) return ""
      const r = run("powershell", ["-NoProfile", "-NonInteractive", "-Command", PS_UNPROTECT], blob)
      return r.status === 0 ? String(r.stdout).trim() : ""
    }
  } catch {
    return ""
  }
  return ""
}

// In-process cache so hot paths (plugin refreshRuntime) don't spawn PowerShell repeatedly.
const cache = new Map<string, { at: number; token: string }>()
export function readNativeCached(configDir: string, engineUrl: string, ttlMs = 60_000): string {
  const key = configDir + "\0" + engineUrl
  const hit = cache.get(key)
  if (hit && Date.now() - hit.at < ttlMs) return hit.token
  const token = readNative(configDir, engineUrl)
  cache.set(key, { at: Date.now(), token })
  return token
}
export function clearNativeCache(): void {
  cache.clear()
}

/** Restrictive-permission file fallback (0600 on POSIX; user-profile ACLs on Windows). */
export function storeFile(configDir: string, engineUrl: string, token: string): string {
  const file = path.join(configDir, "credentials.json")
  fs.mkdirSync(configDir, { recursive: true })
  let tokens: Record<string, string> = {}
  try {
    const parsed = JSON.parse(fs.readFileSync(file, "utf8"))
    if (parsed && typeof parsed.tokens === "object") tokens = parsed.tokens
  } catch {
    // none yet
  }
  tokens[engineUrl] = token
  fs.writeFileSync(file, JSON.stringify({ version: 1, tokens }, null, 2) + "\n", { mode: 0o600 })
  try {
    fs.chmodSync(file, 0o600)
  } catch {
    // POSIX-only
  }
  return file
}

export type StoreResult = { store: StoreKind; location: string }

/** Best available store: native first, restrictive file otherwise. */
export function storeToken(configDir: string, engineUrl: string, token: string): StoreResult {
  const native = storeNative(configDir, engineUrl, token)
  if (native) {
    clearNativeCache()
    return { store: native, location: native === "dpapi" ? dpapiFile(configDir) : native }
  }
  return { store: "file", location: storeFile(configDir, engineUrl, token) }
}
