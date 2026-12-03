-- Persistent retry queue for AI-only extraction (never publication or sending).
CREATE TABLE IF NOT EXISTS public.naaf_ai_jobs (
 draft_id uuid PRIMARY KEY REFERENCES public.naaf_job_drafts(id) ON DELETE CASCADE,
 status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','done','failed','cancelled')),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
 available_at timestamptz NOT NULL DEFAULT now(),
 lease_until timestamptz,
 claim_token uuid,
 last_error text,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS naaf_ai_jobs_due_idx ON public.naaf_ai_jobs(available_at,lease_until)
 WHERE status IN ('queued','running');
ALTER TABLE public.naaf_ai_jobs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.naaf_ai_jobs FROM PUBLIC;
DO $$ DECLARE r text; BEGIN FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')
 LOOP EXECUTE format('REVOKE ALL ON public.naaf_ai_jobs FROM %I',r); END LOOP; END $$;
