/**
 * Prompt 5 dashboard tests: the `scaffold join` browser leg, the Connect your
 * client command, and the owner's access-request queue. The token and secret
 * values must never reach the DOM.
 */

import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import App from "../src/App";
import { AuthProvider } from "../src/lib/auth";
import { ToastProvider } from "../src/components/Toasts";
import { ConfirmProvider } from "../src/components/ConfirmDialog";
import { connectCommand } from "../src/components/ConnectClient";
import { parseCliAuthParams } from "../src/pages/CliAuthPage";
import {
  contextFixture,
  coordinationFixture,
  makeFetchMock,
  memberFixture,
  meFixture,
  projectFixture,
  type MockRoute,
} from "./mocks";

const sessionState = vi.hoisted(() => ({ current: null as unknown }));
vi.mock("../src/lib/supabase", async () => {
  const { buildSupabaseMock } = await import("./mocks");
  return buildSupabaseMock(sessionState);
});

const user = userEvent.setup();
const SENTINEL_TOKEN = "scaffold_UNIT_TEST_TOKEN_0123456789abcdef";
const INVITE = "11111111-2222-3333-4444-555555555555.1893456000.abcdef0123456789abcd";

function renderApp(initialRoute: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <ToastProvider>
          <ConfirmProvider>
            <MemoryRouter initialEntries={[initialRoute]}>
              <App />
            </MemoryRouter>
          </ConfirmProvider>
        </ToastProvider>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const ok = (method: string, path: string, body: unknown, status = 200): MockRoute => ({
  match: (m, p) => m === method && p === path,
  respond: () => ({ status, body }),
});

beforeEach(() => {
  sessionState.current = { user: { id: "account-1", email: "dev@example.com" }, access_token: "fake-jwt" };
  sessionStorage.clear();
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
});

describe("parseCliAuthParams", () => {
  it("accepts a well-formed fragment", () => {
    const p = parseCliAuthParams("#device_code=scaffold-device-abc&user_code=ABC123&port=51234&state=s1&invite=x");
    expect(p).toMatchObject({ port: 51234, state: "s1", userCode: "ABC123" });
  });
  it("rejects a bad port, missing state, or a non-device code", () => {
    expect(parseCliAuthParams("#device_code=scaffold-device-abc&port=80&state=s")).toBeNull();
    expect(parseCliAuthParams("#device_code=scaffold-device-abc&port=51234")).toBeNull();
    expect(parseCliAuthParams("#device_code=evil&port=51234&state=s")).toBeNull();
    expect(parseCliAuthParams("")).toBeNull();
  });
});

describe("connectCommand", () => {
  it("is one safe line: invite + engine only, no token/secret fields", () => {
    const cmd = connectCommand(INVITE, "https://dash.example.com", "https://engine.example.com");
    expect(cmd.startsWith('scaffold join "https://dash.example.com/join/')).toBe(true);
    expect(cmd).toContain(INVITE);
    expect(cmd).toContain("engine=" + encodeURIComponent("https://engine.example.com"));
    expect(cmd.split("\n")).toHaveLength(1);
    expect(cmd).not.toMatch(/scaffold_[A-Za-z0-9]|password|secret/i);
  });
});

describe("/cli-auth (scaffold join browser leg)", () => {
  it("joins, mints the token, hands it to the loopback listener, and never renders it", async () => {
    window.location.hash =
      `#device_code=scaffold-device-xyz&user_code=QWERTY&port=54321&state=state-123&invite=${encodeURIComponent(INVITE)}`;
    const callbacks: { url: string; body: any }[] = [];
    const base = makeFetchMock([
      ok("GET", "/auth/me", meFixture),
      ok("POST", "/projects/join", { user_id: "u1", project_id: "p1", name: "Dev", role: null }, 201),
      ok("POST", "/auth/cli/exchange", { token: SENTINEL_TOKEN, project_id: "p1", account_email: "dev@example.com" }, 201),
    ]);
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith("http://127.0.0.1:54321/callback")) {
        callbacks.push({ url, body: JSON.parse(String(init?.body)) });
        return new Response(null, { status: 204 });
      }
      return base(input, init);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderApp("/cli-auth");
    expect(await screen.findByLabelText("Confirmation code")).toHaveTextContent("QWERTY");
    await user.click(screen.getByRole("button", { name: /approve/i }));
    await waitFor(() => expect(screen.getByText(/^Connected$/)).toBeInTheDocument());

    const sent = fetchMock.mock.calls.map((c) => `${(c[1]?.method ?? "GET").toUpperCase()} ${String(c[0]).replace(/^https?:\/\/[^/]+/, "")}`);
    expect(sent.indexOf("POST /projects/join")).toBeGreaterThan(-1);
    expect(sent.indexOf("POST /auth/cli/exchange")).toBeGreaterThan(sent.indexOf("POST /projects/join"));
    expect(callbacks).toHaveLength(1);
    expect(callbacks[0].url.startsWith("http://127.0.0.1:54321/")).toBe(true); // loopback only
    expect(callbacks[0].body).toEqual({ state: "state-123", token: SENTINEL_TOKEN });
    expect(document.body.innerHTML).not.toContain(SENTINEL_TOKEN);
    expect(sessionStorage.getItem("scaffold.cliAuth")).toBeNull();
  });

  it("explains itself (and does nothing) when opened without the CLI's fragment", async () => {
    vi.stubGlobal("fetch", makeFetchMock([ok("GET", "/auth/me", meFixture)]));
    renderApp("/cli-auth");
    expect(await screen.findByText(/opened by/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /approve/i })).not.toBeInTheDocument();
  });

  it("refuses to relay when the CLI cannot be reached, and still shows no token", async () => {
    window.location.hash = `#device_code=scaffold-device-xyz&user_code=QWERTY&port=54321&state=s&invite=${encodeURIComponent(INVITE)}`;
    const base = makeFetchMock([
      ok("GET", "/auth/me", meFixture),
      ok("POST", "/projects/join", { user_id: "u1", project_id: "p1", name: "Dev", role: null }, 201),
      ok("POST", "/auth/cli/exchange", { token: SENTINEL_TOKEN, project_id: "p1", account_email: null }, 201),
    ]);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input).startsWith("http://127.0.0.1")) throw new TypeError("connection refused");
        return base(input, init);
      }),
    );
    renderApp("/cli-auth");
    await user.click(await screen.findByRole("button", { name: /approve/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not reach the scaffold cli/i);
    expect(document.body.innerHTML).not.toContain(SENTINEL_TOKEN);
  });
});

function teamRoutes(): MockRoute[] {
  return [
    ok("GET", "/auth/me", meFixture),
    ok("GET", "/projects", { projects: [projectFixture] }),
    ok("GET", "/projects/p1/members", [memberFixture]),
    ok("GET", "/projects/p1/tasks", []),
    ok("GET", "/projects/p1/invites", []),
    ok("GET", "/projects/p1/context", contextFixture()),
    ok("GET", "/projects/p1/coordination", coordinationFixture()),
  ];
}

describe("Team page - Connect your client", () => {
  it("shows a one-line scaffold join command after an invite is created", async () => {
    vi.stubGlobal(
      "fetch",
      makeFetchMock([
        ...teamRoutes(),
        ok("POST", "/projects/p1/invite", { invite_id: "i1", invite_url: `/projects/join?code=${INVITE}`, code: INVITE, expires_at_epoch: 1893456000, supabase_role: "member", max_uses: null, use_count: 0, revoked: false }, 201),
      ]),
    );
    renderApp("/projects/p1/team");
    await user.click(await screen.findByRole("button", { name: /create invite/i }));
    const cmd = await screen.findByText(/^scaffold join "/);
    expect(cmd.textContent).toContain(INVITE);
    expect(cmd.textContent).not.toMatch(/scaffold_[A-Za-z0-9]/);
  });
});

describe("Environment page - owner access tooling", () => {
  const envRoutes = (decision: ReturnType<typeof vi.fn>): MockRoute[] => [
    ok("GET", "/auth/me", meFixture),
    ok("GET", "/projects", { projects: [projectFixture] }),
    ok("GET", "/projects/p1/environment", {
      project_id: "p1", project_name: "Test Project",
      variables: [{ id: "v1", project_id: "p1", key: "API_KEY", description: null, required: true, is_secret: true, created_by: null, created_at: "", updated_at: "", configured: true, status: "configured", display_status: "configured" }],
      summary: { total: 1, configured: 1, required_missing: 0, optional_missing: 0 },
    }),
    ok("GET", "/projects/p1/environment/requests", {
      requests: [{ id: "r1", environment_variable_id: "v1", key: "API_KEY", user_id: "u9", user_name: "Teammate", status: "pending", note: "need it", requested_at: "2026-10-01T00:00:00Z", decided_by_name: null, decided_at: null }],
    }),
    ok("GET", "/projects/p1/environment/groups", []),
    ok("GET", "/projects/p1/environment/audit", { events: [{ type: "env_request_created", created_at: "2026-10-01T00:00:00Z", payload: {} }] }),
    ok("GET", "/projects/p1/users", []),
    {
      match: (m, p) => {
        if (m === "POST" && p === "/projects/p1/environment/requests/r1/decision") {
          decision();
          return true;
        }
        return false;
      },
      respond: () => ({ status: 200, body: { status: "approved" } }),
    },
  ];

  it("lists a pending access request and approves it", async () => {
    const decision = vi.fn();
    const fetchMock = makeFetchMock(envRoutes(decision));
    vi.stubGlobal("fetch", fetchMock);
    renderApp("/projects/p1/environment");
    expect(await screen.findByText("Teammate")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: /^approve$/i }));
    await waitFor(() => expect(decision).toHaveBeenCalled());
    const body = JSON.parse(String(fetchMock.mock.calls.find((c) => String(c[0]).endsWith("/decision"))?.[1]?.body));
    expect(body.decision).toBe("approved");
  });
});
