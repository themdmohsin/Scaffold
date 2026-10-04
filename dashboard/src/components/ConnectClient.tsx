import CopyRow from "./CopyRow";
import { ENGINE_URL } from "../config";

/**
 * The ONE safe line a teammate pastes to connect their client. It carries an
 * invite code (a signed, revocable, expiring capability - NOT a credential and
 * NOT a secret value) and the engine URL. Signing in and the personal access
 * token happen in the browser hop; no secret ever appears in this command.
 */
export function connectCommand(code: string, origin: string = window.location.origin, engine: string = ENGINE_URL): string {
  const link = `${origin}/join/${encodeURIComponent(code)}?engine=${encodeURIComponent(engine)}`;
  return `scaffold join "${link}"`;
}

export default function ConnectClient({ code, who }: { code: string; who?: string }) {
  return (
    <section className="stack" aria-labelledby="connect-your-client">
      <h3 id="connect-your-client">Connect your client{who ? ` - ${who}` : ""}</h3>
      <p className="muted">
        Run this once in the project's repo. It opens your browser to sign in, stores your credential in your OS
        credential store, and writes a secret-free <code>.scaffold/project.json</code>. Then{" "}
        <code>scaffold env pull</code> or <code>scaffold run -- &lt;command&gt;</code> fetches only the variables you are
        granted.
      </p>
      <CopyRow
        label="Connect command"
        value={connectCommand(code)}
        note="Contains an invite code only - no passwords, tokens or environment values."
      />
    </section>
  );
}
