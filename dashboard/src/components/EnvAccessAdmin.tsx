/**
 * Prompt 5 owner tooling for the Environment page: grant to a user / role /
 * group / all members (optional expiry), access-request queue (approve/deny),
 * groups, key rotation and the audit trail. Metadata only - nothing here can
 * render, fetch or carry a secret value.
 */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addEnvGroupMember,
  createEnvGroup,
  decideEnvRequest,
  fetchEnvAudit,
  fetchEnvGroups,
  fetchEnvRequests,
  fetchUsers,
  grantEnvAccess,
  grantEnvSubject,
  rotateEnvKey,
  type EnvVariableInfo,
  type GrantSubjectType,
} from "../lib/api";
import { useToast } from "./Toasts";
import { timeAgo } from "../lib/format";

const toIso = (local: string): string | null => (local ? new Date(local).toISOString() : null);

export function GrantForm({
  projectId,
  variable,
  onChanged,
}: {
  projectId: string;
  variable: EnvVariableInfo;
  onChanged: () => void;
}) {
  const { toast } = useToast();
  const [subject, setSubject] = useState<GrantSubjectType>("all");
  const [subjectId, setSubjectId] = useState("");
  const [expires, setExpires] = useState("");
  const groupsQ = useQuery({ queryKey: ["project", projectId, "envgroups"], queryFn: ({ signal }) => fetchEnvGroups(projectId, { signal }) });
  const usersQ = useQuery({ queryKey: ["project", projectId, "users"], queryFn: ({ signal }) => fetchUsers(projectId, { signal }) });

  const grant = useMutation({
    mutationFn: () =>
      subject === "user"
        ? grantEnvAccess(projectId, { environment_variable_id: variable.id, user_id: subjectId })
        : grantEnvSubject(projectId, variable.id, {
            subject_type: subject,
            subject_id: subject === "all" ? null : subjectId,
            expires_at: toIso(expires),
          }),
    onSuccess: () => {
      toast(`Access to ${variable.key} granted`, "success");
      onChanged();
    },
    onError: (err) => toast(err instanceof Error ? err.message : "Grant failed", "error"),
  });

  const needsId = subject !== "all";
  const idValid = !needsId || subjectId !== "";

  return (
    <form
      className="inline-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (idValid) grant.mutate();
      }}
    >
      <label htmlFor={`gs-${variable.id}`} className="sr-only">
        Grant {variable.key} to
      </label>
      <select
        id={`gs-${variable.id}`}
        value={subject}
        onChange={(e) => {
          setSubject(e.target.value as GrantSubjectType);
          setSubjectId("");
        }}
      >
        <option value="all">all members</option>
        <option value="role">a role</option>
        <option value="group">a group</option>
        <option value="user">one person</option>
      </select>
      {subject === "role" && (
        <select aria-label="Role" value={subjectId} onChange={(e) => setSubjectId(e.target.value)}>
          <option value="">choose role</option>
          <option value="owner">owner</option>
          <option value="admin">admin</option>
          <option value="member">member</option>
        </select>
      )}
      {subject === "group" && (
        <select aria-label="Group" value={subjectId} onChange={(e) => setSubjectId(e.target.value)}>
          <option value="">choose group</option>
          {(groupsQ.data ?? []).map((g) => (
            <option key={g.id} value={g.id}>
              {g.name}
            </option>
          ))}
        </select>
      )}
      {subject === "user" && (
        <select aria-label="Person" value={subjectId} onChange={(e) => setSubjectId(e.target.value)}>
          <option value="">choose person</option>
          {(usersQ.data ?? []).map((u) => (
            <option key={u.id} value={u.id}>
              {u.name}
            </option>
          ))}
        </select>
      )}
      {subject !== "user" && (
        <>
          <label htmlFor={`ge-${variable.id}`} className="sr-only">
            Expires (optional)
          </label>
          <input id={`ge-${variable.id}`} type="datetime-local" value={expires} onChange={(e) => setExpires(e.target.value)} />
        </>
      )}
      <button type="submit" disabled={!idValid || grant.isPending}>
        Grant
      </button>
    </form>
  );
}

export function AccessRequestsPanel({ projectId }: { projectId: string }) {
  const { toast } = useToast();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["project", projectId, "envrequests"], queryFn: ({ signal }) => fetchEnvRequests(projectId, undefined, { signal }), retry: false });
  const [expires, setExpires] = useState<Record<string, string>>({});
  const decide = useMutation({
    mutationFn: (v: { id: string; decision: "approved" | "denied" }) =>
      decideEnvRequest(projectId, v.id, v.decision, v.decision === "approved" ? toIso(expires[v.id] ?? "") : null),
    onSuccess: (_d, v) => {
      toast(`Request ${v.decision}`, "success");
      void qc.invalidateQueries({ queryKey: ["project", projectId, "envrequests"] });
      void qc.invalidateQueries({ queryKey: ["project", projectId, "envgrants"] });
      void qc.invalidateQueries({ queryKey: ["project", projectId, "envaudit"] });
    },
    onError: (err) => toast(err instanceof Error ? err.message : "Decision failed", "error"),
  });
  const rows = q.data ?? [];
  const pending = rows.filter((r) => r.status === "pending");

  return (
    <section className="panel" aria-labelledby="env-requests">
      <h2 id="env-requests">Access requests</h2>
      {q.isError && <p className="muted">Requests are visible to admins and owners.</p>}
      {!q.isError && pending.length === 0 && <p className="muted">No pending requests.</p>}
      {pending.length > 0 && (
        <ul className="dep-list">
          {pending.map((r) => (
            <li key={r.id}>
              <strong>{r.user_name ?? r.user_id}</strong> requests <code>{r.key}</code>
              {r.note && <small className="muted"> - {r.note}</small>}
              <small className="muted"> ({timeAgo(r.requested_at)})</small>
              <span className="inline-form">
                <label htmlFor={`rx-${r.id}`} className="sr-only">
                  Grant expires (optional)
                </label>
                <input
                  id={`rx-${r.id}`}
                  type="datetime-local"
                  value={expires[r.id] ?? ""}
                  onChange={(e) => setExpires((s) => ({ ...s, [r.id]: e.target.value }))}
                />
                <button type="button" onClick={() => decide.mutate({ id: r.id, decision: "approved" })}>
                  Approve
                </button>
                <button type="button" className="danger-text" onClick={() => decide.mutate({ id: r.id, decision: "denied" })}>
                  Deny
                </button>
              </span>
            </li>
          ))}
        </ul>
      )}
      {rows.some((r) => r.status !== "pending") && (
        <small className="muted">
          {rows.filter((r) => r.status === "approved").length} approved, {rows.filter((r) => r.status === "denied").length} denied so far.
        </small>
      )}
    </section>
  );
}

export function GroupsPanel({ projectId }: { projectId: string }) {
  const { toast } = useToast();
  const qc = useQueryClient();
  const groupsQ = useQuery({ queryKey: ["project", projectId, "envgroups"], queryFn: ({ signal }) => fetchEnvGroups(projectId, { signal }) });
  const usersQ = useQuery({ queryKey: ["project", projectId, "users"], queryFn: ({ signal }) => fetchUsers(projectId, { signal }) });
  const [name, setName] = useState("");
  const [pick, setPick] = useState<Record<string, string>>({});
  const refresh = () => void qc.invalidateQueries({ queryKey: ["project", projectId, "envgroups"] });

  const create = useMutation({
    mutationFn: () => createEnvGroup(projectId, { name: name.trim() }),
    onSuccess: () => {
      setName("");
      refresh();
    },
    onError: (err) => toast(err instanceof Error ? err.message : "Could not create group", "error"),
  });
  const add = useMutation({
    mutationFn: (v: { groupId: string; userId: string }) => addEnvGroupMember(projectId, v.groupId, v.userId),
    onSuccess: refresh,
    onError: (err) => toast(err instanceof Error ? err.message : "Could not add member", "error"),
  });

  return (
    <section className="panel" aria-labelledby="env-groups">
      <h2 id="env-groups">Groups</h2>
      <p className="muted">Grant a variable to a group once; membership changes apply immediately.</p>
      <ul className="dep-list">
        {(groupsQ.data ?? []).map((g) => (
          <li key={g.id}>
            <strong>{g.name}</strong>{" "}
            <small className="muted">{g.members.map((m) => m.user_name ?? m.user_id).join(", ") || "no members"}</small>
            <span className="inline-form">
              <label htmlFor={`gm-${g.id}`} className="sr-only">
                Add member to {g.name}
              </label>
              <select id={`gm-${g.id}`} value={pick[g.id] ?? ""} onChange={(e) => setPick((s) => ({ ...s, [g.id]: e.target.value }))}>
                <option value="">add member</option>
                {(usersQ.data ?? []).map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name}
                  </option>
                ))}
              </select>
              <button type="button" disabled={!pick[g.id]} onClick={() => add.mutate({ groupId: g.id, userId: pick[g.id] })}>
                Add
              </button>
            </span>
          </li>
        ))}
      </ul>
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim()) create.mutate();
        }}
      >
        <label htmlFor="group-name">New group</label>
        <input id="group-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="backend" maxLength={80} />
        <button type="submit" disabled={!name.trim() || create.isPending}>
          Create
        </button>
      </form>
    </section>
  );
}

export function RotationPanel({ projectId }: { projectId: string }) {
  const { toast } = useToast();
  const rotate = useMutation({
    mutationFn: () => rotateEnvKey(projectId),
    onSuccess: (r) => toast(`Key rotated (${r.rows_reencrypted} stored value(s) re-encrypted)`, "success"),
    onError: (err) => toast(err instanceof Error ? err.message : "Rotation failed", "error"),
  });
  return (
    <section className="panel" aria-labelledby="env-rotation">
      <h2 id="env-rotation">Encryption key</h2>
      <p className="muted">
        Rotating creates a new active key and re-encrypts this project's stored values server-side. Other projects are
        re-encrypted lazily on their next read. Values are never displayed.
      </p>
      <button type="button" className="button ghost" disabled={rotate.isPending} onClick={() => rotate.mutate()}>
        {rotate.isPending ? "Rotating..." : "Rotate encryption key"}
      </button>
    </section>
  );
}

export function AuditPanel({ projectId }: { projectId: string }) {
  const q = useQuery({ queryKey: ["project", projectId, "envaudit"], queryFn: ({ signal }) => fetchEnvAudit(projectId, 25, { signal }), retry: false });
  const events = q.data ?? [];
  return (
    <section className="panel" aria-labelledby="env-audit">
      <h2 id="env-audit">Access audit</h2>
      {events.length === 0 && <p className="muted">No environment access events yet.</p>}
      <ul className="dep-list">
        {events.map((e, i) => (
          <li key={e.id ?? i}>
            <code>{e.type}</code> <small className="muted">{timeAgo(e.created_at)}</small>
          </li>
        ))}
      </ul>
    </section>
  );
}
