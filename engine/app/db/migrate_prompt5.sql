-- Prompt 5 migration — ONE-STEP ONBOARDING & SECURE ENVIRONMENT TRANSFER.
-- Idempotent, additive only (freeze rule: no renames, no drops). Safe to run
-- any number of times; the ordered migration runner records it as 0008.
--
-- What this adds on top of Phase 5 (0005) and Phase 6 (0006):
--   1. environment_access becomes a GRANT table for four subject kinds:
--        subject_type='user'  -> the frozen per-user grant (user_id set)
--        subject_type='role'  -> everyone holding that project_members role
--        subject_type='group' -> members of an environment_groups row
--        subject_type='all'   -> every active member of the project
--      plus per-grant expiry (expires_at) and revocation (revoked_at).
--      Legacy rows keep working unchanged: they are subject_type='user'.
--   2. environment_groups + environment_group_members — additive group
--      abstraction for grants (roster users AND agents are members).
--   3. environment_requests — the access-request queue (approve/deny) so a
--      member can ask for a variable without ever touching a value.
--   4. RLS (SELECT-only, member-scoped) on the new public tables, mirroring
--      migrate_auth.sql — anon/authenticated can only ever read metadata rows
--      of projects they belong to. Wrapped in DO blocks so plain-Postgres dev
--      rigs (no auth.uid()) apply the rest of the file cleanly.
--
-- SECURITY: no secret VALUE is stored in any new table. Values remain solely
-- in scaffold_secrets.environment_secrets (schema 0005), behind the grant
-- checks in services/secret_store.py + services/environment.py.

-- ---------------------------------------------------------------------------
-- 1. environment_access: grant subjects + expiry + revocation (additive cols)
-- ---------------------------------------------------------------------------
-- user_id becomes nullable: legacy/'user' grants always set it; role/group/all
-- grants carry the subject in subject_id instead. Relaxing NOT NULL is
-- backward compatible (existing rows and code paths are untouched).
ALTER TABLE environment_access ALTER COLUMN user_id DROP NOT NULL;
ALTER TABLE environment_access ADD COLUMN IF NOT EXISTS subject_type TEXT NOT NULL DEFAULT 'user';
ALTER TABLE environment_access ADD COLUMN IF NOT EXISTS subject_id TEXT;
ALTER TABLE environment_access ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
ALTER TABLE environment_access ADD COLUMN IF NOT EXISTS revoked_at TIMESTAMPTZ;

-- One consistent shape per subject kind. Legacy 'user' rows (user_id set,
-- subject_id NULL) satisfy this as-is; subject grants carry user_id NULL.
DO $$
BEGIN
  ALTER TABLE environment_access ADD CONSTRAINT env_access_subject_shape CHECK (
    (subject_type = 'user'  AND user_id    IS NOT NULL AND subject_id IS NULL) OR
    (subject_type = 'role'  AND user_id    IS NULL     AND subject_id IS NOT NULL) OR
    (subject_type = 'group' AND user_id    IS NULL     AND subject_id IS NOT NULL) OR
    (subject_type = 'all'   AND user_id    IS NULL     AND subject_id IS NULL)
  );
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- Idempotency for grants: one row per (variable, subject, subject-instance).
-- For 'user' rows the instance is user_id itself (legacy rows: many users per
-- variable); for role/group the instance is subject_id; 'all' is one per var.
CREATE UNIQUE INDEX IF NOT EXISTS ux_env_access_subject
  ON environment_access (
    environment_variable_id,
    subject_type,
    COALESCE(subject_id, ''),
    COALESCE(user_id::text, '')
  );
CREATE INDEX IF NOT EXISTS idx_env_access_subject_type ON environment_access(subject_type);
CREATE INDEX IF NOT EXISTS idx_env_access_active ON environment_access(environment_variable_id)
  WHERE revoked_at IS NULL;

-- ---------------------------------------------------------------------------
-- 2. Groups — additive group abstraction over the existing `users` roster
--    (developers AND agents; both are users rows).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS environment_groups (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id  UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name        TEXT NOT NULL,
  description TEXT,
  created_by  UUID REFERENCES users(id) ON DELETE SET NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT env_group_name_shape CHECK (char_length(name) BETWEEN 1 AND 80),
  CONSTRAINT env_group_project_name_unique UNIQUE (project_id, name)
);

CREATE TABLE IF NOT EXISTS environment_group_members (
  group_id  UUID NOT NULL REFERENCES environment_groups(id) ON DELETE CASCADE,
  user_id   UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  added_by  UUID REFERENCES users(id) ON DELETE SET NULL,
  added_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT env_group_member_unique UNIQUE (group_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_env_group_members_user ON environment_group_members(user_id);
CREATE INDEX IF NOT EXISTS idx_env_groups_project ON environment_groups(project_id);

-- ---------------------------------------------------------------------------
-- 3. Access requests — the queue owners approve/deny. Carries NO secret value
--    and never will: key name, requester, status, safe note only.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS environment_requests (
  id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id              UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  environment_variable_id UUID NOT NULL REFERENCES environment_variables(id) ON DELETE CASCADE,
  user_id                 UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  status                  TEXT NOT NULL DEFAULT 'pending',
  note                    TEXT,
  requested_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  decided_by              UUID REFERENCES users(id) ON DELETE SET NULL,
  decided_at              TIMESTAMPTZ,
  CONSTRAINT env_request_status CHECK (status IN ('pending', 'approved', 'denied', 'revoked')),
  CONSTRAINT env_request_note_len CHECK (char_length(note) <= 500)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_env_request_pending
  ON environment_requests (environment_variable_id, user_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_env_requests_project ON environment_requests(project_id, status);

-- ---------------------------------------------------------------------------
-- 4. RLS on the new/changed public tables (mirrors migrate_auth.sql):
--    SELECT-only for active members. Wrapped per-statement so rigs without
--    Supabase's auth.uid() / roles still apply the rest of the file.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  ALTER TABLE environment_groups ENABLE ROW LEVEL SECURITY;
EXCEPTION WHEN OTHERS THEN NULL; END $$;
DO $$
BEGIN
  ALTER TABLE environment_group_members ENABLE ROW LEVEL SECURITY;
EXCEPTION WHEN OTHERS THEN NULL; END $$;
DO $$
BEGIN
  ALTER TABLE environment_requests ENABLE ROW LEVEL SECURITY;
EXCEPTION WHEN OTHERS THEN NULL; END $$;

DO $$
BEGIN
  CREATE POLICY member_read ON public.environment_groups FOR SELECT TO anon, authenticated
  USING (scaffold_is_active_member(environment_groups.project_id));
EXCEPTION WHEN OTHERS THEN NULL; END $$;
DO $$
BEGIN
  CREATE POLICY member_read ON public.environment_group_members FOR SELECT TO anon, authenticated
  USING (
    EXISTS (
      SELECT 1 FROM environment_groups g
      WHERE g.id = environment_group_members.group_id
        AND scaffold_is_active_member(g.project_id)
    )
  );
EXCEPTION WHEN OTHERS THEN NULL; END $$;
DO $$
BEGIN
  CREATE POLICY member_read ON public.environment_requests FOR SELECT TO anon, authenticated
  USING (scaffold_is_active_member(environment_requests.project_id));
EXCEPTION WHEN OTHERS THEN NULL; END $$;

-- Realtime: publish the new metadata tables (dashboard live updates).
DO $$
BEGIN
  ALTER PUBLICATION supabase_realtime ADD TABLE public.environment_groups;
EXCEPTION WHEN duplicate_object THEN NULL; WHEN undefined_object THEN NULL; END $$;
DO $$
BEGIN
  ALTER PUBLICATION supabase_realtime ADD TABLE public.environment_requests;
EXCEPTION WHEN duplicate_object THEN NULL; WHEN undefined_object THEN NULL; END $$;
