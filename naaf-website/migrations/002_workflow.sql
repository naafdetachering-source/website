-- Additive workflow schema; compatible with the existing Supabase intake tables.
-- Application access is server-side only. This migration must never grant Data API access.
CREATE TABLE IF NOT EXISTS naaf_sources (
 id uuid PRIMARY KEY, name text NOT NULL UNIQUE,
 kind text NOT NULL CHECK (kind IN ('portal','email','direct','manual')),
 source_url text, active boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS naaf_incoming_messages (
 id uuid PRIMARY KEY, source_id uuid REFERENCES naaf_sources(id),
 external_message_id text, subject text, sender text, received_at timestamptz NOT NULL DEFAULT now(),
 body_text text, body_html_sanitized text, manual_text text,
 ingestion_state text NOT NULL DEFAULT 'new' CHECK (ingestion_state IN ('new','processing','processed','review','failed','archived')),
 content_hash text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS naaf_source_attachments (
 id uuid PRIMARY KEY, message_id uuid NOT NULL REFERENCES naaf_incoming_messages(id) ON DELETE CASCADE,
 original_name text NOT NULL, storage_path text, mime_type text, size_bytes bigint CHECK (size_bytes >= 0),
 sha256 text, extracted_text text, extraction_status text NOT NULL DEFAULT 'pending'
 CHECK (extraction_status IN ('pending','extracted','review','failed')),
 document_kind text NOT NULL DEFAULT 'unknown' CHECK (document_kind IN ('request','offer_template','requirements','terms','other','unknown')),
 external_reference text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS naaf_job_drafts (
 id uuid PRIMARY KEY, message_id uuid REFERENCES naaf_incoming_messages(id), external_reference text,
 version integer NOT NULL DEFAULT 1 CHECK (version > 0),
 public_fields jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(public_fields)='object'),
 private_fields jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(private_fields)='object'),
 validation_warnings jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(validation_warnings)='array'),
 status text NOT NULL DEFAULT 'concept' CHECK (status IN ('concept','review','approved','rejected','archived')),
 reviewed_by uuid, reviewed_at timestamptz, created_at timestamptz NOT NULL DEFAULT now()
);
-- Keep legacy Supabase Auth reviewer FK intact. Flask uses a separate verified admin identity.
ALTER TABLE naaf_job_drafts ADD COLUMN IF NOT EXISTS reviewed_by_admin text;
ALTER TABLE naaf_job_drafts ADD COLUMN IF NOT EXISTS published_opdracht_id integer REFERENCES opdrachten(id);
ALTER TABLE naaf_job_drafts DROP CONSTRAINT IF EXISTS naaf_job_drafts_check;
ALTER TABLE naaf_job_drafts ADD CONSTRAINT naaf_job_drafts_check
 CHECK (status <> 'approved' OR ((reviewed_by IS NOT NULL OR NULLIF(reviewed_by_admin,'') IS NOT NULL) AND reviewed_at IS NOT NULL));
CREATE TABLE IF NOT EXISTS naaf_extraction_evidence (
 id uuid PRIMARY KEY, draft_id uuid NOT NULL REFERENCES naaf_job_drafts(id) ON DELETE CASCADE,
 attachment_id uuid REFERENCES naaf_source_attachments(id), field_path text NOT NULL,
 source_kind text NOT NULL CHECK (source_kind IN ('email_body','attachment','manual_text')),
 source_location text, extracted_value jsonb, source_excerpt text,
 confidence numeric CHECK (confidence BETWEEN 0 AND 100), needs_review boolean NOT NULL DEFAULT true,
 CHECK (source_kind <> 'attachment' OR attachment_id IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS naaf_message_external_unique ON naaf_incoming_messages(source_id,external_message_id) WHERE external_message_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS naaf_message_hash_unique ON naaf_incoming_messages(content_hash) WHERE content_hash IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS naaf_draft_one_publication ON naaf_job_drafts(published_opdracht_id) WHERE published_opdracht_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS naaf_drafts_status_idx ON naaf_job_drafts(status, created_at DESC);
CREATE INDEX IF NOT EXISTS naaf_attachments_message_idx ON naaf_source_attachments(message_id);
CREATE TABLE IF NOT EXISTS naaf_candidate_preferences (
 professional_id integer PRIMARY KEY REFERENCES professional_aanmeldingen(id) ON DELETE CASCADE,
 hotlist boolean NOT NULL DEFAULT false, available_confirmed_at timestamptz,
 desired_functions text NOT NULL DEFAULT '', desired_regions text NOT NULL DEFAULT '',
 max_distance_km integer CHECK (max_distance_km BETWEEN 0 AND 500),
 hours_min integer CHECK (hours_min BETWEEN 1 AND 60), hours_max integer CHECK (hours_max BETWEEN 1 AND 60),
 desired_work_mode text NOT NULL DEFAULT '', shift_preference text NOT NULL DEFAULT '',
 min_hourly_rate integer CHECK (min_hourly_rate >= 0), min_salary integer CHECK (min_salary >= 0),
 notes text NOT NULL DEFAULT '', updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK (hours_min IS NULL OR hours_max IS NULL OR hours_min <= hours_max)
);
CREATE INDEX IF NOT EXISTS naaf_hotlist_idx ON naaf_candidate_preferences(hotlist, available_confirmed_at);
-- Application account ownership: do not infer identity solely from an unverified email.
ALTER TABLE sollicitaties ADD COLUMN IF NOT EXISTS professional_id integer REFERENCES professional_aanmeldingen(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS sollicitaties_professional_idx ON sollicitaties(professional_id);
CREATE INDEX IF NOT EXISTS sollicitaties_opdracht_idx ON sollicitaties(opdracht_id);
CREATE INDEX IF NOT EXISTS professional_email_lower_idx ON professional_aanmeldingen(lower(email));
CREATE TABLE IF NOT EXISTS naaf_login_attempts (
 key_hash text PRIMARY KEY, attempts integer NOT NULL, expires_at timestamptz NOT NULL
);
-- Existing data access risks are addressed by separate controlled migration 003.
DO $$
DECLARE t text; r text;
BEGIN
 FOR t IN SELECT unnest(ARRAY['naaf_sources','naaf_incoming_messages','naaf_source_attachments','naaf_job_drafts','naaf_extraction_evidence','naaf_candidate_preferences','naaf_login_attempts']) LOOP
   EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
   EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC',t);
   FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated') LOOP
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM %I',t,r);
   END LOOP;
 END LOOP;
END $$;
CREATE TABLE IF NOT EXISTS naaf_match_distances (
 opdracht_id integer NOT NULL REFERENCES opdrachten(id) ON DELETE CASCADE,
 professional_id integer NOT NULL REFERENCES professional_aanmeldingen(id) ON DELETE CASCADE,
 distance_km integer NOT NULL CHECK(distance_km BETWEEN 0 AND 1000),
 PRIMARY KEY(opdracht_id,professional_id)
);
ALTER TABLE naaf_match_distances ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON naaf_match_distances FROM PUBLIC;
DO $$ DECLARE r text; BEGIN FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')
 LOOP EXECUTE format('REVOKE ALL ON naaf_match_distances FROM %I',r); END LOOP; END $$;
