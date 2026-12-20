-- Werkvoorbereider, calculator, tekenaar en BIM-modelleur zijn gesplitst in
-- elektrotechniek (E) en werktuigbouwkunde (W). Bestaande gegevens krijgen de
-- discipline op basis van titel/omschrijving; zonder W-signaal wordt het E.
DO $$
DECLARE oud text;
BEGIN
  FOREACH oud IN ARRAY ARRAY['Werkvoorbereider','Calculator','Technisch tekenaar','BIM-modelleur'] LOOP
    UPDATE public.opdrachten
       SET functiegebied = oud || CASE
         WHEN (titel || ' ' || coalesce(omschrijving, '')) ~* '(werktuig|w-install|klimaat|hvac|sanitair|luchtbehandel)'
          AND NOT (titel || ' ' || coalesce(omschrijving, '')) ~* '(elektro|e-install)'
         THEN ' werktuigbouwkunde' ELSE ' elektrotechniek' END
     WHERE functiegebied = oud;

    UPDATE public.naaf_job_drafts
       SET public_fields = jsonb_set(public_fields, '{functiegebied}', to_jsonb(oud || CASE
         WHEN (coalesce(public_fields->>'titel', '') || ' ' || coalesce(public_fields->>'omschrijving', '')) ~* '(werktuig|w-install|klimaat|hvac|sanitair|luchtbehandel)'
          AND NOT (coalesce(public_fields->>'titel', '') || ' ' || coalesce(public_fields->>'omschrijving', '')) ~* '(elektro|e-install)'
         THEN ' werktuigbouwkunde' ELSE ' elektrotechniek' END))
     WHERE public_fields->>'functiegebied' = oud;
  END LOOP;
END $$;
