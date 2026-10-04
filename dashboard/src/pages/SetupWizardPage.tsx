/**
 * /projects/:id/setup - first-run flow for an owner:
 *   1 project created -> 2 repository -> 3 environment variables -> 4 grants
 *   -> 5 invite teammates + each teammate's one-line connect command.
 *
 * Reuses the existing environment/invite components; nothing here renders a
 * secret value (values are typed into write-only password fields in
 * DefineVariable and never fetched back).
 */

import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createInvite, fetchEnvironment, fetchProjects } from "../lib/api";
import { useProject } from "./ProjectLayout";
import { useToast } from "../components/Toasts";
import ConnectClient from "../components/ConnectClient";
import { GrantForm } from "../components/EnvAccessAdmin";
import { DefineVariable } from "./EnvironmentPage";

function Step({ n, title, done, children }: { n: number; title: string; done: boolean; children: React.ReactNode }) {
  return (
    <section className="panel stack" aria-labelledby={`step-${n}`}>
      <h2 id={`step-${n}`}>
        {n}. {title} {done && <span className="pill">done</span>}
      </h2>
      {children}
    </section>
  );
}

export default function SetupWizardPage() {
  const { projectId, role } = useProject();
  const qc = useQueryClient();
  const { toast } = useToast();
  const projectsQ = useQuery({ queryKey: ["projects"], queryFn: ({ signal }) => fetchProjects({ signal }) });
  const envQ = useQuery({ queryKey: ["project", projectId, "environment"], queryFn: ({ signal }) => fetchEnvironment(projectId, { signal }) });
  const [codes, setCodes] = useState<{ role: "member" | "admin"; code: string }[]>([]);
  const [inviteRole, setInviteRole] = useState<"member" | "admin">("member");

  const project = projectsQ.data?.find((p) => p.id === projectId);
  const vars = envQ.data?.variables ?? [];
  const refreshEnv = () => void qc.invalidateQueries({ queryKey: ["project", projectId, "environment"] });

  const invite = useMutation({
    mutationFn: () => createInvite(projectId, { supabase_role: inviteRole, max_uses: 1 }),
    onSuccess: (inv) => setCodes((c) => [...c, { role: inviteRole, code: inv.code }]),
    onError: (err) => toast(err instanceof Error ? err.message : "Invite failed", "error"),
  });

  if (role !== "owner") {
    return (
      <div className="panel" role="alert">
        Only the project owner runs first-time setup. <Link to="../overview">Back to overview</Link>
      </div>
    );
  }

  return (
    <div className="stack">
      <div className="page-head">
        <h1>Set up {project?.name ?? "your project"}</h1>
      </div>

      <Step n={1} title="Project created" done>
        <p className="muted">Your project exists and you own it.</p>
      </Step>

      <Step n={2} title="Link your repository" done={Boolean(project?.github_repo)}>
        {project?.github_repo ? (
          <p>
            Linked to <code>{project.github_repo}</code>. Teammates can use <code>scaffold join --clone</code> to clone it.
          </p>
        ) : (
          <p className="muted">
            No GitHub repo was set when the project was created. In your local checkout run <code>scaffold init</code> to
            bind it to this project (writes the secret-free <code>.scaffold/project.json</code>).
          </p>
        )}
      </Step>

      <Step n={3} title="Define environment variables" done={vars.length > 0}>
        <p className="muted">Values are write-only: stored encrypted on the server and never displayed again.</p>
        <DefineVariable projectId={projectId} onDone={refreshEnv} />
      </Step>

      <Step n={4} title="Configure grants" done={false}>
        {vars.length === 0 && <p className="muted">Define a variable first.</p>}
        {vars.map((v) => (
          <div key={v.id} className="stack">
            <strong>
              <code>{v.key}</code>
            </strong>
            <GrantForm projectId={projectId} variable={v} onChanged={refreshEnv} />
          </div>
        ))}
        <small className="muted">
          Nobody (including you) receives a value without a grant. You can add groups and expiry on the Environment page.
        </small>
      </Step>

      <Step n={5} title="Invite teammates" done={codes.length > 0}>
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            invite.mutate();
          }}
        >
          <label htmlFor="wiz-role">Join as</label>
          <select id="wiz-role" value={inviteRole} onChange={(e) => setInviteRole(e.target.value as "member" | "admin")}>
            <option value="member">member</option>
            <option value="admin">admin</option>
          </select>
          <button type="submit" className="button primary" disabled={invite.isPending}>
            Create single-use invite
          </button>
        </form>
        {codes.map((c, i) => (
          <ConnectClient key={c.code} code={c.code} who={`teammate ${i + 1} (${c.role})`} />
        ))}
      </Step>

      <div className="row-end">
        <Link className="button primary" to="../overview">
          Finish
        </Link>
      </div>
    </div>
  );
}
