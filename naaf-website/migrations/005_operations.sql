-- Additief: accounts, CRM, meldingen en workerstatus. Bestaande gegevens blijven behouden.
ALTER TABLE public.professional_aanmeldingen ADD COLUMN IF NOT EXISTS email_verified_at timestamptz;
ALTER TABLE public.professional_aanmeldingen ADD COLUMN IF NOT EXISTS auth_version integer NOT NULL DEFAULT 0;
ALTER TABLE public.vacature_alerts ADD COLUMN IF NOT EXISTS confirmed_at timestamptz;
ALTER TABLE public.vacature_alerts ADD COLUMN IF NOT EXISTS confirm_hash text;
ALTER TABLE public.vacature_alerts ADD COLUMN IF NOT EXISTS confirm_expires_at timestamptz;
CREATE TABLE IF NOT EXISTS public.naaf_account_tokens (
    token_hash text PRIMARY KEY,
    professional_id integer NOT NULL REFERENCES public.professional_aanmeldingen(id) ON DELETE CASCADE,
    email text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('verify','reset')),
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS naaf_account_tokens_person_idx ON public.naaf_account_tokens(professional_id);
CREATE TABLE IF NOT EXISTS public.naaf_admin_mfa (
    email text PRIMARY KEY,
    secret_stamp text NOT NULL,
    last_step bigint NOT NULL
);
CREATE TABLE IF NOT EXISTS public.naaf_crm_profiles (
    professional_id integer PRIMARY KEY REFERENCES public.professional_aanmeldingen(id) ON DELETE CASCADE,
    stage text NOT NULL DEFAULT 'nieuw' CHECK (stage IN ('nieuw','contact','intake','beschikbaar','voorgesteld','gesprek','geplaatst','niet_beschikbaar')),
    followup_on date,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS naaf_crm_followup_idx ON public.naaf_crm_profiles(followup_on);
CREATE TABLE IF NOT EXISTS public.naaf_crm_contacts (
    id uuid PRIMARY KEY,
    professional_id integer NOT NULL REFERENCES public.professional_aanmeldingen(id) ON DELETE CASCADE,
    channel text NOT NULL CHECK(channel IN ('telefoon','email','gesprek','notitie')),
    summary text NOT NULL CHECK(length(summary) BETWEEN 1 AND 4000),
    contacted_at timestamptz NOT NULL DEFAULT now(),
    created_by text NOT NULL
);
CREATE INDEX IF NOT EXISTS naaf_crm_contacts_person_idx ON public.naaf_crm_contacts(professional_id,contacted_at DESC);
CREATE TABLE IF NOT EXISTS public.naaf_notifications (
    id uuid PRIMARY KEY,
    event_key text NOT NULL UNIQUE,
    kind text NOT NULL CHECK(kind IN ('deadline','followup','match','inbox','worker')),
    title text NOT NULL,
    detail text NOT NULL DEFAULT '',
    opdracht_id integer REFERENCES public.opdrachten(id) ON DELETE CASCADE,
    draft_id uuid REFERENCES public.naaf_job_drafts(id) ON DELETE CASCADE,
    professional_id integer REFERENCES public.professional_aanmeldingen(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at timestamptz
);
CREATE INDEX IF NOT EXISTS naaf_notifications_unread_idx ON public.naaf_notifications(created_at DESC) WHERE read_at IS NULL;
CREATE TABLE IF NOT EXISTS public.naaf_worker_status (
    worker text PRIMARY KEY,
    checked_at timestamptz NOT NULL DEFAULT now(),
    last_success_at timestamptz,
    status text NOT NULL CHECK (status IN ('ok','error','disabled'))
);
-- Bron en actualiteit zijn nodig om stad-tot-stad schattingen niet als geverifieerde afstand te behandelen.
ALTER TABLE public.naaf_match_distances ADD COLUMN IF NOT EXISTS distance_source text NOT NULL DEFAULT 'manual';
ALTER TABLE public.naaf_match_distances ADD COLUMN IF NOT EXISTS calculated_at timestamptz;
ALTER TABLE public.naaf_match_distances ADD COLUMN IF NOT EXISTS origin_city text;
ALTER TABLE public.naaf_match_distances ADD COLUMN IF NOT EXISTS destination_city text;
DO $$ DECLARE t text; r text; BEGIN
 FOR t IN SELECT unnest(ARRAY['naaf_account_tokens','naaf_admin_mfa','naaf_crm_profiles','naaf_crm_contacts','naaf_notifications','naaf_worker_status']) LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
    EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC',t);
    FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated') LOOP
       EXECUTE format('REVOKE ALL ON TABLE public.%I FROM %I',t,r);
    END LOOP;
 END LOOP;
END $$;
