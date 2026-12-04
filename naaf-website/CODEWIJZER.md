# NAAF — je code terugvinden in VS Code

In deze map draait de website op Python en Flask, met PostgreSQL in Supabase.
HTML bepaalt de inhoud van de pagina; CSS bepaalt de opmaak. Jinja vult de
HTML in met gegevens die door Python zijn opgehaald.

## Waar moet ik zijn?

| Bestand | Waarvoor? | Zoekterm in VS Code (Ctrl+F) |
|---|---|---|
| `app.py` | Flask-routes, database, registratie, inloggen, sollicitaties en e-mail | `def contact_professional` of `def opdrachten_lijst` |
| `vacature_filters.py` | Zoekwoorden, gecombineerde zoekfilters, sorteren | `past_bij_filters` |
| `templates/voor_professionals.html` | Aanmeldformulier voor technische professionals | `intake-card` |
| `templates/voor_bedrijven.html` | Aanvraagformulier voor bedrijven | `intake-card` |
| `templates/opdrachten.html` | Vacaturelijst en zichtbare zoekfilters | `jobs-filter` |
| `templates/base.html` | Navigatie en footer op alle pagina’s | `brand-mark` |
| `static/style.css` | Logo, kleuren, layout en mobiel | `MERKLOGO`, `CENTRALE AANMELDFORMULIEREN`, `ZOEKEN EN FILTEREN` |
| `workflow.py` | EML/PDF import, tekstfiltering, hotlist en matchscore | `score_candidate`, `top_four` |
| `admin_workflow.py` | Beheer: inbox, concepten, goedkeuren, matching | `def draft`, `def inbox` |
| `mail_worker.py` | Achtergrondproces voor vacaturemails | `poll_once` |
| `ai_queue.py` | AI-wachtrij, wachttijd en opnieuw proberen | `run_one` |
| `security.py` | Upload-, redirect- en bestandsbeveiliging | `validate_upload` |
| `backup.py` | Versleutelde back-up | `create_backup` |
| `migrations/` | Versiebeheerde wijzigingen in het databaseschema | bestandsnaam met versienummer |
| `tests/` | Automatische tests met fictieve gegevens | `test_` |
| `.env.example` | Overzicht configuratievariabelen, geen wachtwoorden | `GROQ_API_KEY` |

## Voorbeeld: waar verander ik iets?

- Groter logo? Zoek in CSS op `MERKLOGO`; pas de breedte en lettergrootte aan.
- Nieuw zoekfilter? Voeg de naam toe aan `FILTER_VELDEN` en de vergelijking aan
  `past_bij_filters`; voeg het invoerveld toe aan `templates/opdrachten.html`.
  Schrijf er ook een test voor in `tests/test_vacature_filters.py`.
- Nieuw aanmeldveld? Pas het HTML-formulier, de servervalidatie in `app.py`
  en zo nodig het databaseschema aan. Pas databasevelden nooit alleen in HTML aan.
- Andere matchweging? Bekijk `score_candidate` in `workflow.py`.

## Leesbare Python

De Python-code gebruikt vier spaties, consistente opmaak (Black), duidelijke
functies en docstrings. Commentaren leggen vooral uit **waarom** een controle
of beslissing bestaat. De bestaande veldnamen blijven behouden om de database
compatibel te houden. Gebruik Ctrl+Shift+F om door alle bestanden te zoeken.

Installeer voor ontwikkeling optioneel Black:
```bash
python -m pip install black==25.1.0 pytest
python -m black --check app.py workflow.py admin_workflow.py ai_queue.py mail_worker.py security.py backup.py vacature_filters.py tests
python -m pytest -q
```

De integratietesten gebruiken `TEST_DATABASE_URL` en een aparte
PostgreSQL-testdatabase. Gebruik daarvoor **nooit** je productie-URL. Zie
`WORKFLOW.md` voor de volledige uitrol- en beveiligingsprocedure.

## Prioriteitsfunctionaliteiten

| Bestand | Verantwoordelijkheid |
|---|---|
| `account_security.py` | E-mailverificatie, resetlinks, TOTP en intrekking sessies |
| `operations.py` | CRM, werkvoorraad, deadlines en systeemstatus |
| `travel_routes.py` | Indicatieve autoroutes op basis van woonplaatscentra |
| `migrations/005_operations.sql` | Additieve beveiligde tabellen en accountkolommen |
| `scripts/daily_backup.sh` | Versleutelde back-up op VPS; stopt diensten tijdelijk en herstart ze |
| `Dockerfile.backup` | Afzonderlijk back-upimage met pg_dump en age |
