/**
 * /cli-auth - the browser leg of `scaffold join`.
 *
 * The CLI opens this page with a URL FRAGMENT (never sent to any server):
 *   #device_code=...&user_code=ABC123&port=PPPP&state=...&invite=<code>&engine=<url>
 *
 * On Approve, with the user's own signed-in session:
 *   1. redeem the invite (join the project),
 *   2. POST /auth/cli/exchange -> a scoped personal access token,
 *   3. hand the token to the CLI over LOOPBACK (http://127.0.0.1:<port>/callback)
 *      together with the CLI's one-time `state`.
 * The token is held in a local variable only: it is never rendered, never
 * stored, never logged. If the loopback hop fails, nothing is displayed -
 * the user just re-runs `scaffold join`.
 */

import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { cliExchange, joinProject } from "../lib/api";

export interface CliAuthParams {
  deviceCode: string;
  userCode: string;
  port: number;
  state: string;
  invite: string;
}

export const CLI_AUTH_KEY = "scaffold.cliAuth";

/** Parse the fragment (or the copy RequireAuth stashed across the sign-in hop). Pure. */
export function parseCliAuthParams(raw: string | null | undefined): CliAuthParams | null {
  const p = new URLSearchParams((raw ?? "").replace(/^#/, ""));
  const port = Number(p.get("port"));
  const deviceCode = p.get("device_code") ?? "";
  const state = p.get("state") ?? "";
  if (!deviceCode.startsWith("scaffold-device-") || !state || !Number.isInteger(port) || port < 1024 || port > 65535) {
    return null;
  }
  return { deviceCode, userCode: p.get("user_code") ?? "", port, state, invite: p.get("invite") ?? "" };
}

export default function CliAuthPage() {
  const params = useMemo(
    () => parseCliAuthParams(window.location.hash) ?? parseCliAuthParams(sessionStorage.getItem(CLI_AUTH_KEY)),
    [],
  );
  const [phase, setPhase] = useState<"ask" | "working" | "done" | "error">("ask");
  const [message, setMessage] = useState("");

  const finish = () => {
    sessionStorage.removeItem(CLI_AUTH_KEY);
    if (window.location.hash) window.history.replaceState({}, "", window.location.pathname);
  };

  async function approve() {
    if (!params) return;
    setPhase("working");
    try {
      if (params.invite) await joinProject({ code: params.invite });
      const minted = await cliExchange(params.deviceCode);
      const res = await fetch(`http://127.0.0.1:${params.port}/callback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ state: params.state, token: minted.token }),
      });
      if (!res.ok) throw new Error("The Scaffold CLI did not accept the approval.");
      finish();
      setPhase("done");
    } catch (err) {
      setPhase("error");
      setMessage(
        err instanceof TypeError
          ? "Could not reach the Scaffold CLI on this computer. Is `scaffold join` still running? (Some browsers block localhost calls from https pages - run `scaffold join` again.)"
          : err instanceof Error
            ? err.message
            : "Approval failed.",
      );
    }
  }

  return (
    <div className="shell">
      <header className="topbar">
        <span className="brand">
          <Link to="/projects">Scaffold</Link>
        </span>
      </header>
      <main className="page page-narrow">
        <div className="page-head">
          <h1>Connect your client</h1>
        </div>
        {!params ? (
          <div className="panel" role="alert">
            <p>This page is opened by <code>scaffold join &lt;invite&gt;</code>. Run that command in your terminal.</p>
          </div>
        ) : phase === "done" ? (
          <div className="panel stack" role="status">
            <h2>Connected</h2>
            <p>You can close this tab and return to your terminal. Your credential never appeared on this page.</p>
            <Link className="button primary" to="/projects">
              Open the dashboard
            </Link>
          </div>
        ) : (
          <div className="panel stack">
            <p>
              A <strong>Scaffold CLI</strong> on your computer is asking to sign in as you. Confirm this code matches your
              terminal:
            </p>
            <p>
              <code className="copy-value" aria-label="Confirmation code">
                {params.userCode}
              </code>
            </p>
            <p className="muted">
              Approving joins the project (if you are not already a member) and gives that CLI a personal access token you
              can revoke any time from your projects page. No environment values are shown or transferred here.
            </p>
            {phase === "error" && (
              <p className="error-text" role="alert">
                {message}
              </p>
            )}
            <div className="row-end">
              <Link className="button ghost" to="/projects" onClick={finish}>
                Cancel
              </Link>
              <button type="button" className="button primary" disabled={phase === "working"} onClick={() => void approve()}>
                {phase === "working" ? "Approving..." : "Approve"}
              </button>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
