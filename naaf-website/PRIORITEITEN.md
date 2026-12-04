# Prioriteiten NAAF – veilig activeren

Deze update voegt de prioriteiten toe zonder bestaande records te wissen.
Migratie 005 draait bij app-start en trekt publieke Data API-rechten in voor
alle nieuwe tabellen. Test eerst met een aparte database. Maak een recente
database- én private-bestandenback-up vóór deployment.

## Accounts en 2FA

- Inschrijven kan zonder account of wachtwoord. Kandidaten ontvangen een
  gewone aanmeldbevestiging, geen automatische activatielink. Wie vrijwillig
  het profielportaal wil gebruiken, vraagt bij Inloggen een verificatielink aan.
  Alleen de mailboxeigenaar kiest dan een wachtwoord (minstens 12 tekens).
  Oude professionalaccounts moeten eenmalig hun e-mailadres bevestigen voordat
  zij opnieuw inloggen. Oude sessies vervallen.
- SMTP is nodig voor e-mailbevestigingen en vrijwillige accountactivering, niet
  om een inschrijving in de database te kunnen opslaan. Controleer `SITE_URL` (HTTPS, jouw NAAF-domein), SMTP en de
  afzender. Test met een eigen testadres; verstuur geen testmails naar kandidaten.
- Beheerder: genereer lokaal een willekeurige 20-byte Base32 TOTP-secret, voer
  deze handmatig in een authenticator in (tijdgebaseerd, 6 cijfers, 30 seconden,
  SHA-1). Bewaar de herstelkopie versleuteld buiten de server. Zet
  `ADMIN_TOTP_SECRET` daarna in hosting secrets. Gebruik dezelfde ADMIN_EMAIL
  en het bestaande wachtwoord. Na activering zijn eerdere beheerdersessies
  ongeldig; test in een aparte browser. Geen secret committen, delen of tonen.
  Herstel bij verloren toestel loopt via geautoriseerde toegang tot hosting:
  roteer de secret en stel de nieuwe authenticator in. Zet de 2FA niet blijvend uit.

## Inbox, AI en meldingen

- In Beheer → Systeem zie je of IMAP, SMTP en Groq zijn ingesteld en of de
  achtergrondworker recent succesvol heeft gedraaid. Configuratie is niet
  hetzelfde als een geslaagde live verbinding.
- Een aparte mailbox/map, IMAP TLS en toegestane afzenders blijven nodig.
  Forward alleen vacaturemails die NAAF mag verwerken. Start op de VPS:
  `docker compose --profile mail up -d --build`.
- Zet `IMAP_AI_AUTOMATIC=1` pas na beoordeling van de verwerkersvoorwaarden
  en een succesvolle test met een fictieve opdracht. Groq ontvangt geen cv's.
- De werkvoorraad ververst bij openen van Dashboard/Meldingen en iedere
  worker-ronde (120 seconden). Deadlinegrenzen 7, 3, 0 dagen en verstreken;
  follow-up op CRM-datum; mogelijke hotlistmatches en mislukte AI-taken.
  Geen automatische voordracht of ongevraagde kandidaatmail. De bestaande
  opt-in vacature-alerts blijven apart. 
- Contactgeschiedenis en CRM-fases zijn admin-only. Notities uitsluitend
  voor zakelijke, noodzakelijke informatie; kandidaten hebben geen toegang
  tot de interne notities. Stel een bewaartermijn vast.

## Reisafstand

De berekening gebruikt een eenduidige woonplaatsnaam, geen adres of GPS.
Stel na goedkeuring `ROUTE_GEOCODER_URL` (PDOK Free API) en
`ROUTE_OSRM_URL` (eigen of goedgekeurde OSRM-service) in. Gebruik geen
publieke OSRM-demoserver als productievoorziening.
In matching van een gepubliceerde vacature: bevestig dat alleen geschikte
plaatsnamen worden gebruikt en start automatische berekening van maximaal
5 ontbrekende routes per actie. Zo blijft de webrequest begrensd. Schattingen
zijn stad-tot-stad autoreisafstanden, geen woon-werkroute op adresniveau;
geen harde afwijzing op basis van een schatting. Handmatig bevestigde
afstanden hebben voorrang. Ongeldige of ambigue plaatsen leiden tot onbekend.

## Back-ups en VPS

- Gebruik een actuele, passende pg_dump-client (backupimage PostgreSQL 17;
  wijzig de versie als Supabase ooit een nieuwere major heeft).
- Genereer het age-sleutelpaar op een apart systeem; alleen de publieke
  recipient staat in VPS-secrets. Privésleutel nooit op de VPS. Zet
  `BACKUP_AGE_RECIPIENT` en kies een private back-updirectory. Controleer
  de maprechten: alleen beheer mag de bestanden benaderen.
- Test `bash scripts/daily_backup.sh` handmatig. Het script stopt alleen
  de actieve compose web/mailprocessen, maakt een versleuteld archief en
  start de diensten ook bij fout opnieuw. Geen andere gelijktijdige
  schrijvers naar de database toegestaan. Plan een onderhoudsmoment.
- Voeg na geslaagde test een cronjob/systemd-timer toe, bijv. dagelijks 03:00
  in VPS-tijdzone. Optioneel: configureer rclone met een goedgekeurde
  externe opslag en geef `BACKUP_OFFSITE_REMOTE` mee aan het script.
  Stel ook `BACKUP_DIR` in dezelfde scheduler-omgeving in als in compose.
  Offsite overdracht betreft alleen versleutelde .age bestanden. Bewaar
  voldoende vrije schijfruimte; beleid voor verwijdering pas na hersteltest.
- Test herstel in een afzonderlijke Supabase-compatibele database en
  private uploadmap. Backup bevat public schema en bestanden, niet
  Supabase Auth of andere schema's. De database/host moet compatibel zijn.
- Hosttoegang, secrets, daadwerkelijk starten van workers, dagelijkse timer
  en hersteltest zijn noodzakelijk voordat dit als geactiveerd geldt.

De systemd-voorbeeldbestanden staan in `deploy/`. Pas de absolute projectmap
en scheduler-environment aan, voer eerst een handmatige hersteltest uit, en
installeer de service en timer pas daarna met `systemctl enable --now
naaf-backup.timer`. De systeemstatus registreert uitsluitend succes van
het lokale versleutelde archief; onafhankelijke offsite-kopie en hersteltest
blijven apart te controleren. Nieuwe vacature-alerts gebruiken een bevestigingslink
(double opt-in); oude onbevestigde alerts ontvangen geen vacaturemails.
