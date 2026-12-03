# Controle voor databasebeveiliging — 4 december 2026
Productieproject: naafs DB, Supabase.
In de vijf bestaande publieke tabellen stond RLS uit en hadden anon/authenticated volledige tabelrechten. Alle tabellen zijn eigendom van postgres.
SQL-statistieken bevestigden dat de live Flask-query voor actieve opdrachten 141 keer uitgevoerd is als postgres; de andere vier tabelquery's zijn eveneens als postgres uitgevoerd. Er zijn geen policies op deze vijf tabellen. De postgres-rol heeft BYPASSRLS; de anon/authenticated-rollen niet.
Bestaande rijaantallen vóór wijziging: opdrachten 6, professionals 1, sollicitaties 1, bedrijfsaanvragen 1, alerts 0. Deze aantallen komen overeen met de eerdere audit. De eerder gemelde volledige databaseback-up van 3 december is niet op deze machine beschikbaar voor hercontrole; daarom is voor de uitsluitend rechten-wijziging de actuele ACL apart vastgelegd. De wijziging verwijdert geen records of bestanden.
ACL per tabel vóór wijziging: postgres=arwdDxtm/postgres,anon=arwdDxtm/postgres,authenticated=arwdDxtm/postgres,service_role=arwdDxtm/postgres. RLS=false, FORCE RLS=false.
Noodherstel: beoordeel uitsluitend met administrator; herstel niet publiek lees/schrijfrecht als workaround. Voor de website is postgres-toegang behouden; herstel van de oude ACL zou de beveiligingsfout opnieuw introduceren.
