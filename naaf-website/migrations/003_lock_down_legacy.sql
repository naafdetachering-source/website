-- MANUAL application only after verified backup and compatibility check.
-- This site uses server-side PostgreSQL; validate DATABASE_URL role before applying.
BEGIN;
DO $$
DECLARE t text; r text;
BEGIN
 FOR t IN SELECT unnest(ARRAY['bedrijf_aanvragen','professional_aanmeldingen','opdrachten','sollicitaties','vacature_alerts']) LOOP
   EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
   EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC',t);
   FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated') LOOP
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM %I',t,r);
   END LOOP;
 END LOOP;
END $$;
COMMIT;
