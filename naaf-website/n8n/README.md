# NAAF — n8n-koppeling (Gmail → vacatureconcept → bestaande matching)

## Veilig ontwerp
Deze workflow leest uitsluitend berichten met het Gmail-label `naaf-vacatures`, maximaal 10 niet-verwerkte berichten per vijf minuten. Alleen de echte Gmail API levert de originele mail/PDF's (RAW). NAAF controleert een aparte bearer-sleutel plus de toegestane afzender en gebruikt de bestaande import, deduplicatie en PDF-extractie. Na bevestigde opslag krijgt de Gmail-mail `naaf-verwerkt` (geen verwijdering, geen wijziging van gelezen/ongelezen). Mislukte/ongeautoriseerde mails krijgen die markering niet. Kijk regelmatig in Gmail op `label:naaf-vacatures -label:naaf-verwerkt`; als meer dan 10 mislukte mails de batch blokkeren, handel die handmatig af.

De aparte planning verwerkt hoogstens één item uit de bestaande AI-wachtrij per twee minuten en vernieuwt de interne meldingen voor de bestaande hotlistmatching/deadlines/CRM. Er is géén publieke vacaturepublicatie, automatische afwijzing, cv-export, verzending of tariefkeuze. De administrator beoordeelt de concepten en publicatierechten in /admin/inbox. Beheer → Meldingen → Sollicitaties en inschrijvingen vergelijken toont per actieve opdracht ook alle inschrijvingen en directe sollicitaties, zonder automatische afwijzing. De geplande scoremeldingen blijven voor de bevestigde, beschikbare hotlist.

## 1. Server voorbereiden
- Eerst testomgeving plus database- én private-bestandenback-up. CI gebruikt uitsluitend een geïsoleerde PostgreSQL-testdatabase. Activeer niet op productie zolang tests en back-up niet zijn gecontroleerd. Met NAAF_DB_FILES=1 worden nieuwe uploads in naaf_private.uploads opgeslagen via de bestaande serververbinding. Bewaak de databasegrootte. Eerdere lokale bestanden worden niet automatisch overgezet.
- Na beoordeling en deploy naar de juiste omgeving: voeg in Render Environment een willekeurige aparte `NAAF_N8N_TOKEN` van minstens 32 tekens toe (genereer bijvoorbeeld lokaal met Python: `python -c "import secrets; print(secrets.token_hex(32))"`). Nooit naar chat of Git kopiëren.
- Voeg `NAAF_N8N_ALLOWED_SENDERS` toe: komma-gescheiden volledige e-mailadressen van gecontroleerde aanbieders, aanvankelijk alleen je eigen afzender voor een fictieve test. De From-header is geen bewijs van identiteit/rechten. Gebruik een Gmail-filter of handmatige labelkeuze; nooit de volledige mailbox.
- Laat `NAAF_N8N_AI_AUTOMATIC=0` voor de eerste test. Pas na controle van verwerkersvoorwaarden, dataretentie en bronrechten mag je kiezen voor `1`. De reeds ingestelde `GROQ_API_KEY` blijft op de server. Deze sleutel komt niet in n8n.
- Laat de oude IMAP-worker uitgeschakeld als n8n deze inbox verwerkt. Geen RLS- of databasegebruikerwijziging nodig.
- Check dat private PDF-bestanden duurzaam op de server worden bewaard. De API accepteert maximaal 14 MiB originele mail (limiet door Base64 en HTTP-body); te grote of niet-ondersteunde bijlagen handmatig in de bestaande inbox verwerken. Controleer uitval, bijlagen en berichten met alleen een portallink.

## 2. Gmail
Maak twee exact zo gespelde labels in Gmail: `naaf-vacatures` en `naaf-verwerkt`. Hang het eerste in de test alleen aan één fictieve vacaturemail. Voeg later filters toe voor specifiek toegestane platformafzenders. Nooit automatisch sollicitaties/cv's of alle zakelijke mails labelen.

Voor self-hosted n8n gebruik je een eigen Google OAuth-webclient:
- In Google Cloud Console een project kiezen/maken, Gmail API inschakelen, OAuth-toestemmingsscherm voor je eigen account instellen.
- In n8n: Credentials → Gmail OAuth2 API → nieuwe credential. Kopieer de daadwerkelijk getoonde OAuth Redirect URL exact naar Authorized redirect URIs in de Google OAuth-webclient. Client ID en Client Secret uitsluitend in de credential zetten.
- Indien beschikbaar: Custom Scopes aanzetten en alleen `https://www.googleapis.com/auth/gmail.modify` invullen. Daarmee kan deze workflow lezen en labels toevoegen. Dit is accountbrede OAuth-toegang; een exclusieve vacaturemailbox verdient de voorkeur.
- Voeg bij een extern OAuth-project in testmodus je eigen Google-account toe als testgebruiker. Google kan testmodus-tokens na zeven dagen laten verlopen; keur een duurzame passende configuratie goed voor productie. Log in met de juiste Gmail-account.
- Officiële instructies: https://docs.n8n.io/integrations/builtin/credentials/google/oauth-single-service/

## 3. n8n importeren
1. Download `NAaf-Gmail-vacatures.json` en importeer via menu → Import from File.
2. Maak één **Header Auth** credential: Name `Authorization`, Value `Bearer <jouw afzonderlijke NAAF-token>`. Gebruik deze voor alle drie de NAAF HTTP-nodes.
3. Selecteer de Gmail OAuth2 credential op alle Gmail HTTP-nodes.
4. De standaard URL is https://naafdetachering.nl; vervang alle NAAF-URL's door de staging-URL voor de test. Test eerst Handmatige controle → Test verbinding met NAAF (verwacht `ok: true`, `mode: draft_only`, afzenders geconfigureerd).
5. Test de vacaturetak apart met de fictieve gelabelde mail, bevestig één concept in /admin/inbox en label `naaf-verwerkt`. Verwijder uitsluitend dat verwerkte label van de testmail en herhaal: geen dubbel concept. Controleer dat niet-geautoriseerde mail geweigerd wordt. Test de AI-werkvoorraad apart.
6. Pas daarna publiceer/activeer je de n8n-workflow. De geplande takken lopen alleen wanneer n8n actief is. Een uitgeschakelde pc stopt de verwerking; voor 24/7 gebruik verplaats je n8n later naar een geschikte server.
7. Workflow bewaart geen uitvoeringspayloads; ook dan: gebruik een beveiligde Docker-installatie met updates, eigen n8n-encryptiesleutel, toegang alleen lokaal, en beperk de hoeveelheid vertrouwelijke mail. Deel geen screenshots met kandidaatdata of credentials.

## API
- GET /api/n8n/status: uitsluitend configuratievlaggen, nooit de geheime waarde.
- POST /api/n8n/vacaturemail: JSON `{gmail_id, raw}`. Return 201 nieuwe import of 200 bestaande import, met `ok`, `draft_id`, `gmail_id`, `created`. Alle andere responses blijven onverwerkt.
- POST /api/n8n/werkvoorraad: één AI-wachtrijtaak indien geactiveerd; interne meldingen actualiseren.
- Deze routes zijn uitsluitend met de eigen bearer-sleutel toegankelijk. CSRF-uitzondering geldt alleen voor de twee machine-POST-endpoints. Een token geeft geen toegang tot cv's, reguliere beheerroutes, DB of publicatie.

Testen: `pytest -q`; integration tests draaien alleen met TEST_DATABASE_URL in een geïsoleerde testdatabase. Lokale n8n/Gmail end-to-end integratie moet nog handmatig worden getest door eigenaar.
