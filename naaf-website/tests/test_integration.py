"""Tests against an isolated PostgreSQL instance; never run on production."""

import os
import uuid
from datetime import date, timedelta
import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="requires isolated PostgreSQL"
)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    os.environ["NAAF_SKIP_INIT"] = "1"
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    os.environ["DB_SSLMODE"] = "disable"
    os.environ["UPLOAD_FOLDER"] = str(tmp_path_factory.mktemp("private"))
    import app

    app.DATABASE_URL = os.environ["TEST_DATABASE_URL"]
    app.UPLOAD_FOLDER = os.environ["UPLOAD_FOLDER"]
    app.ADMIN_EMAIL = "admin@example.com"
    app.ADMIN_PASSWORD = "Test only!"
    app.app.config.update(
        TESTING=True, SECRET_KEY="test-only", SESSION_COOKIE_SECURE=False
    )
    app.init_db()
    app.init_db()
    return app


def test_import_review_publish_and_match(demo):
    app = demo
    client = app.app.test_client()
    client.get("/admin/login")
    with client.session_transaction() as s:
        s["is_admin"] = True
        s["csrf_token"] = "testing"
    tag = "test-" + uuid.uuid4().hex[:8]
    r = client.post(
        "/admin/inbox/import",
        data={
            "csrf_token": "testing",
            "subject": tag,
            "sender": "source@example.com",
            "body": "Werkvoorbereider\nMaximumtarief: 98765\n",
        },
    )
    assert r.status_code == 302
    route = r.location
    assert client.get(route).status_code == 200
    assert (
        client.post(
            "/admin/inbox/import",
            data={
                "csrf_token": "testing",
                "subject": tag,
                "sender": "source@example.com",
                "body": "Werkvoorbereider\nMaximumtarief: 98765\n",
            },
        ).location
        == route
    )
    with app.app.app_context():
        db = app.get_db()
        assert (
            db.execute(
                "SELECT COUNT(*) AS n FROM opdrachten WHERE titel=%s", (tag,)
            ).fetchone()["n"]
            == 0
        )
    fields = {
        "csrf_token": "testing",
        "titel": tag,
        "functiegebied": "Werkvoorbereider",
        "locatie": "Haarlem",
        "uren": "36 uur",
        "uren_min": "36",
        "contractvorm": "Detachering",
        "samenvatting": "Technische opdracht",
        "omschrijving": "Plan het werk.",
        "eisen": "VCA",
        "sollicitatie_deadline": (date.today() + timedelta(days=5)).isoformat(),
        "private_notes": "Intern 98765",
    }
    after = client.post(route, data={**fields, "action": "publish"})
    assert after.status_code == 302
    with app.app.app_context():
        assert (
            app.get_db()
            .execute("SELECT COUNT(*) AS n FROM opdrachten WHERE titel=%s", (tag,))
            .fetchone()["n"]
            == 0
        )
    assert client.post(route, data={**fields, "action": "save"}).status_code == 302
    assert (
        client.post(
            route, data={**fields, "action": "publish", "confirm_review": "yes"}
        ).status_code
        == 302
    )
    assert (
        client.post(
            route, data={**fields, "action": "publish", "confirm_review": "yes"}
        ).status_code
        == 302
    )
    with app.app.app_context():
        rows = (
            app.get_db()
            .execute("SELECT id,notities FROM opdrachten WHERE titel=%s", (tag,))
            .fetchall()
        )
        assert len(rows) == 1 and rows[0]["notities"] == "Intern 98765"
        ident = rows[0]["id"]
    public = app.app.test_client().get("/opdrachten/" + str(ident))
    assert public.status_code == 200 and b"98765" not in public.data
    assert (
        client.get("/admin/opdrachten/" + str(ident) + "/matching").status_code == 200
    )
    assert client.get("/admin/hotlist").status_code == 200
    assert client.get("/admin/account").status_code == 200


def test_legacy_rls_isolated(demo):
    from pathlib import Path

    with demo.connect_db() as db:
        db.execute(
            "DO $$ BEGIN CREATE ROLE anon NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$"
        )
        db.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON opdrachten TO anon")
        db.commit()
        db.execute(
            (
                Path(demo.__file__).parent / "migrations" / "003_lock_down_legacy.sql"
            ).read_text()
        )
        assert db.execute(
            "SELECT relrowsecurity FROM pg_class WHERE relname='opdrachten'"
        ).fetchone()[0]
        assert not db.execute(
            "SELECT has_table_privilege('anon','opdrachten','SELECT')"
        ).fetchone()[0]


def test_ai_queue_keeps_concepts_and_retries(demo):
    from ai_queue import enqueue, run_one
    from workflow import import_message
    from admin_workflow import generate_draft

    with demo.app.app_context():
        db = demo.get_db()
        draft, _ = import_message(
            db,
            {
                "subject": "queue-" + uuid.uuid4().hex,
                "sender": "source@example.com",
                "body": "Monteur gezocht",
                "attachments": [],
            },
            demo.UPLOAD_FOLDER,
        )
        enqueue(db, draft)
        db.commit()

        def unavailable(_):
            raise demo.AIExtractError("rate", retryable=True, retry_after=300)

        assert run_one(db, generate_draft, unavailable, demo.AIExtractError)
        job = db.execute(
            "SELECT status,attempts,available_at>now() AS delayed FROM naaf_ai_jobs WHERE draft_id=%s",
            (draft,),
        ).fetchone()
        assert job["status"] == "queued" and job["attempts"] == 1 and job["delayed"]
        assert (
            db.execute(
                "SELECT status FROM naaf_job_drafts WHERE id=%s", (draft,)
            ).fetchone()["status"]
            == "concept"
        )
        db.execute(
            "UPDATE naaf_ai_jobs SET available_at=now() WHERE draft_id=%s", (draft,)
        )
        db.commit()
        assert run_one(
            db,
            generate_draft,
            lambda _: {
                "titel": "Monteur",
                "functiegebied": "Elektromonteur",
                "eisen": ["VCA"],
            },
            demo.AIExtractError,
        )
        assert (
            db.execute(
                "SELECT status FROM naaf_ai_jobs WHERE draft_id=%s", (draft,)
            ).fetchone()["status"]
            == "done"
        )
        assert (
            db.execute(
                "SELECT status FROM naaf_job_drafts WHERE id=%s", (draft,)
            ).fetchone()["status"]
            == "review"
        )


def test_beide_aanmeldformulieren(demo, monkeypatch):
    """Een echte lokale database, fictieve invoer en géén echte e-mailverzending."""
    import io
    from pathlib import Path

    berichten = []

    def verzend_niet_echt(subject, body, to_address, *args, **kwargs):
        berichten.append((subject, to_address))
        return True

    monkeypatch.setattr(demo, "send_email", verzend_niet_echt)
    client = demo.app.test_client()
    for path in ("/voor-professionals", "/voor-bedrijven"):
        html = client.get(path).get_data(as_text=True)
        assert "intake-centered" in html and "intake-card" in html
        assert "privacyverklaring" in html
        assert 'name="wachtwoord"' not in html
        assert 'name="wachtwoord_bevestig"' not in html
    contact = client.get("/contact").get_data(as_text=True)
    assert "contact-routes" in contact
    assert 'class="btn btn-ghost-light"' not in contact
    assert "Stuur ons een e-mail" in contact
    assert "Plaats een aanvraag" in contact
    with client.session_transaction() as sessie:
        sessie["csrf_token"] = "test-intake"

    token = uuid.uuid4().hex[:8]
    bedrijf_email = f"bedrijf-{token}@example.com"
    kandidaat_email = f"kandidaat-{token}@example.com"
    response = client.post(
        "/contact/bedrijf",
        data={
            "csrf_token": "test-intake",
            "bedrijfsnaam": "Fictief installatiebedrijf",
            "contactpersoon": "Test contact",
            "email": bedrijf_email,
            "functie": "Werkvoorbereider",
            "toelichting": "Fictieve testaanvraag.",
        },
    )
    assert response.status_code == 302 and "voor-bedrijven" in response.location

    response = client.post(
        "/contact/professional",
        data={
            "csrf_token": "test-intake",
            "naam": "Fictieve professional",
            "email": kandidaat_email,
            "telefoon": "0612345678",
            "woonplaats": "Haarlem",
            "vakgebied": "Installatie- en elektrotechniek",
            "voorkeur": "detachering",
            "cv": (io.BytesIO(b"%PDF-1.7\nFictief testbestand"), "test-cv.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302 and "voor-professionals" in response.location
    with demo.app.app_context():
        db = demo.get_db()
        bedrijf = db.execute(
            "SELECT functie FROM bedrijf_aanvragen WHERE email=%s", (bedrijf_email,)
        ).fetchone()
        kandidaat = db.execute(
            "SELECT vakgebied, cv_bestandsnaam, wachtwoord_hash FROM professional_aanmeldingen WHERE email=%s",
            (kandidaat_email,),
        ).fetchone()
        assert bedrijf["functie"] == "Werkvoorbereider"
        assert kandidaat["vakgebied"] == "Installatie- en elektrotechniek"
        assert kandidaat["wachtwoord_hash"] is None
        assert (
            db.execute(
                "SELECT count(*) AS n FROM naaf_account_tokens WHERE email=%s",
                (kandidaat_email,),
            ).fetchone()["n"]
            == 0
        )
        cv = Path(demo.UPLOAD_FOLDER) / kandidaat["cv_bestandsnaam"]
        assert cv.is_file() and cv.stat().st_mode & 0o777 == 0o600
    assert {bedrijf_email, kandidaat_email}.issubset({adres for _, adres in berichten})
    assert [subject for subject, adres in berichten if adres == kandidaat_email] == [
        "We hebben je aanmelding ontvangen | naaf"
    ]


def test_account_link_ownership_and_reset(demo, monkeypatch):
    """Mailboxeigenaar kiest het wachtwoord; reset maakt eerdere sessies ongeldig."""
    import re
    from werkzeug.security import generate_password_hash
    from account_security import issue_account_link, token_hash

    email = f"auth-{uuid.uuid4().hex}@example.com"
    messages = []

    def fake_send(subject, body, to):
        messages.append((subject, body, to))
        return True

    monkeypatch.setattr(demo, "send_email", fake_send)

    with demo.app.app_context():
        db = demo.get_db()
        row = db.execute(
            """INSERT INTO professional_aanmeldingen(aangemaakt_op,naam,email,vakgebied,wachtwoord_hash)
                         VALUES ('2026-12-04','Test auth',%s,'Installatie- en elektrotechniek',%s) RETURNING id""",
            (email, generate_password_hash("Before verification!")),
        ).fetchone()
        db.commit()
        ident = row["id"]
        assert issue_account_link(db, email, "https://naafdetachering.nl", fake_send)
        token = re.search(r"/bevestigen/([A-Za-z0-9_-]+)", messages[-1][1]).group(1)
        assert db.execute(
            "SELECT token_hash FROM naaf_account_tokens WHERE professional_id=%s",
            (ident,),
        ).fetchone()["token_hash"] == token_hash(token)
        assert token_hash(token) != token
    client = demo.app.test_client()
    with client.session_transaction() as s:
        s["csrf_token"] = "auth"
    old = client.post(
        "/admin/login",
        data={
            "csrf_token": "auth",
            "email": email,
            "wachtwoord": "Before verification!",
        },
    )
    # Not verified, no session yet.
    assert "/admin/login" in old.location
    with client.session_transaction() as s:
        assert not s.get("professional_id")
    path = "/account/bevestigen/" + token
    assert client.get(path).status_code == 200
    assert client.get(path).headers["Referrer-Policy"] == "no-referrer"
    assert (
        client.post(
            path,
            data={
                "csrf_token": "auth",
                "wachtwoord": "Nieuw wachtwoord 123!",
                "bevestig": "Nieuw wachtwoord 123!",
            },
        ).status_code
        == 302
    )
    with client.session_transaction() as s:
        s["csrf_token"] = "auth"
    assert (
        client.post(
            path,
            data={
                "csrf_token": "auth",
                "wachtwoord": "Ander wachtwoord 123!",
                "bevestig": "Ander wachtwoord 123!",
            },
        ).status_code
        == 400
    )
    assert client.post(
        "/admin/login",
        data={
            "csrf_token": "auth",
            "email": email,
            "wachtwoord": "Nieuw wachtwoord 123!",
        },
    ).location.endswith("/professional")
    assert client.get("/professional").status_code == 200
    with demo.app.app_context():
        db = demo.get_db()
        assert issue_account_link(db, email, "https://naafdetachering.nl", fake_send)
        reset = re.search(r"/bevestigen/([A-Za-z0-9_-]+)", messages[-1][1]).group(1)
    other = demo.app.test_client()
    with other.session_transaction() as s:
        s["csrf_token"] = "reset"
    assert (
        other.post(
            "/account/bevestigen/" + reset,
            data={
                "csrf_token": "reset",
                "wachtwoord": "Nieuw herstel 456!",
                "bevestig": "Nieuw herstel 456!",
            },
        ).status_code
        == 302
    )
    assert client.get("/professional").status_code == 302
    # Account routes ignore unknown emails and do not send real mail.
    with demo.app.app_context():
        assert not issue_account_link(
            demo.get_db(),
            "unknown@example.com",
            "https://naafdetachering.nl",
            fake_send,
        )


def test_admin_mfa_and_replay(demo, monkeypatch):
    import account_security

    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    monkeypatch.setattr(demo, "ADMIN_TOTP_SECRET", secret)
    monkeypatch.setattr(account_security.time, "time", lambda: 59)
    client = demo.app.test_client()
    with client.session_transaction() as s:
        s["csrf_token"] = "mfa"
        s["is_admin"] = True
    assert client.get("/admin/account").status_code == 302
    with client.session_transaction() as s:
        s["csrf_token"] = "mfa"
    form = {
        "csrf_token": "mfa",
        "email": demo.ADMIN_EMAIL,
        "wachtwoord": demo.ADMIN_PASSWORD,
    }
    assert client.post("/admin/login", data=form).location.endswith("/admin/login")
    assert client.post(
        "/admin/login", data={**form, "totp_code": "287082"}
    ).location.endswith("/admin/account")
    assert client.get("/admin/account").status_code == 200
    other = demo.app.test_client()
    with other.session_transaction() as s:
        s["csrf_token"] = "mfa"
    assert other.post(
        "/admin/login", data={**form, "totp_code": "287082"}
    ).location.endswith("/admin/login")
    assert other.get("/admin/account").status_code == 302


def test_crm_deadline_notifications_private(demo):
    from operations import refresh_notifications
    from datetime import date

    future = date.today() + timedelta(days=2)
    with demo.app.app_context():
        db = demo.get_db()
        email = f"crm-{uuid.uuid4().hex}@example.com"
        person = db.execute(
            """INSERT INTO professional_aanmeldingen(aangemaakt_op,naam,email,vakgebied)
                            VALUES ('2026-12-04','Test kandidaat',%s,'Installatie- en elektrotechniek') RETURNING id""",
            (email,),
        ).fetchone()
        job = db.execute(
            """INSERT INTO opdrachten(aangemaakt_op,titel,functiegebied,locatie,samenvatting,omschrijving,sollicitatie_deadline)
                         VALUES ('2026-12-04','Test deadline','Elektromonteur','Haarlem','Test','Test',%s) RETURNING id""",
            (future.isoformat(),),
        ).fetchone()
        db.commit()
    c = demo.app.test_client()
    path = f"/admin/crm/{person['id']}"
    assert c.get(path).status_code == 302
    assert c.get("/admin/meldingen").status_code == 302
    with c.session_transaction() as s:
        s["csrf_token"] = "crm"
        s["is_admin"] = True
    assert (
        c.post(
            path,
            data={
                "csrf_token": "crm",
                "action": "profile",
                "stage": "intake",
                "followup_on": date.today().isoformat(),
            },
        ).status_code
        == 302
    )
    assert (
        c.post(
            path,
            data={
                "csrf_token": "crm",
                "action": "contact",
                "channel": "telefoon",
                "summary": "Private testnotitie",
            },
        ).status_code
        == 302
    )
    assert b"Private testnotitie" in c.get(path).data
    assert c.get("/admin/crm").status_code == 200
    assert c.get("/admin/systeem").status_code == 200
    assert c.get("/admin/meldingen").status_code == 200
    with demo.app.app_context():
        db = demo.get_db()
        refresh_notifications(db, functions=demo.FUNCTIES)
        refresh_notifications(db, functions=demo.FUNCTIES)
        notif = db.execute(
            "SELECT id FROM naaf_notifications WHERE professional_id=%s AND kind='followup'",
            (person["id"],),
        ).fetchall()
        assert len(notif) == 1
        assert (
            db.execute(
                "SELECT count(*) AS n FROM naaf_notifications WHERE opdracht_id=%s AND kind='deadline'",
                (job["id"],),
            ).fetchone()["n"]
            == 1
        )
    assert (
        c.post(
            "/admin/meldingen", data={"csrf_token": "crm", "id": str(notif[0]["id"])}
        ).status_code
        == 302
    )
    with demo.app.app_context():
        db = demo.get_db()
        assert db.execute(
            "SELECT read_at FROM naaf_notifications WHERE id=%s", (notif[0]["id"],)
        ).fetchone()["read_at"]
        # The test database has an anon role from the earlier security test.
        anon = db.execute(
            "SELECT has_table_privilege('anon','naaf_crm_contacts','SELECT') AS permitted"
        ).fetchone()
        assert not anon["permitted"]


def test_vacature_alert_double_optin(demo, monkeypatch):
    import re

    messages = []

    def fake_send(subject, body, to, *args, **kwargs):
        messages.append((subject, body, to))
        return True

    monkeypatch.setattr(demo, "send_email", fake_send)
    email = f"alert-{uuid.uuid4().hex}@example.com"
    client = demo.app.test_client()
    with client.session_transaction() as s:
        s["csrf_token"] = "alert"
    assert (
        client.post(
            "/vacature-alert",
            data={
                "csrf_token": "alert",
                "email": email,
                "functie": "Elektromonteur",
                "regio": "Testregio",
            },
        ).status_code
        == 302
    )
    token = re.search(r"/bevestigen/([A-Za-z0-9_-]+)", messages[-1][1]).group(1)
    with demo.app.app_context():
        db = demo.get_db()
        assert (
            db.execute(
                "SELECT confirmed_at FROM vacature_alerts WHERE email=%s", (email,)
            ).fetchone()["confirmed_at"]
            is None
        )
        before = len(messages)
        demo.stuur_vacature_alerts(
            1,
            "Test",
            "Installatie- en elektrotechniek",
            "Elektromonteur",
            "Testregio",
            "Test",
        )
        assert len(messages) == before
    path = "/vacature-alert/bevestigen/" + token
    assert client.get(path).status_code == 200
    assert client.post(path, data={"csrf_token": "alert"}).status_code == 200
    with demo.app.app_context():
        db = demo.get_db()
        row = db.execute(
            "SELECT confirmed_at,confirm_hash FROM vacature_alerts WHERE email=%s",
            (email,),
        ).fetchone()
        assert row["confirmed_at"] and row["confirm_hash"] is None
        before = len(messages)
        demo.stuur_vacature_alerts(
            1,
            "Test",
            "Installatie- en elektrotechniek",
            "Elektromonteur",
            "Testregio",
            "Test",
        )
        assert len(messages) == before + 1 and messages[-1][2] == email


def test_n8n_ingest_deduplicates_and_never_publishes(demo, monkeypatch):
    import base64
    from email.message import EmailMessage

    token = "test-only-" + "a" * 40
    tag = "test-n8n-" + uuid.uuid4().hex
    monkeypatch.setenv("NAAF_N8N_TOKEN", token)
    monkeypatch.setenv("NAAF_N8N_ALLOWED_SENDERS", "vacatures@example.com")
    monkeypatch.setenv("NAAF_N8N_AI_AUTOMATIC", "1")
    mail = EmailMessage()
    mail["Subject"] = tag
    mail["From"] = "vacatures@example.com"
    mail["To"] = "inbox@example.com"
    mail["Message-ID"] = f"<{tag}@example.com>"
    mail.set_content("Elektromonteur, 40 uur, VCA vereist.")
    body = {"gmail_id": tag, "raw": base64.urlsafe_b64encode(mail.as_bytes()).decode()}
    headers = {"Authorization": "Bearer " + token}
    client = demo.app.test_client()
    with demo.app.app_context():
        before = demo.get_db().execute("SELECT count(*) AS n FROM opdrachten").fetchone()["n"]
    first = client.post("/api/n8n/vacaturemail", headers=headers, json=body)
    assert first.status_code == 201
    second = client.post("/api/n8n/vacaturemail", headers=headers, json=body)
    assert second.status_code == 200 and not second.json["created"]
    assert second.json["draft_id"] == first.json["draft_id"]
    identifier = uuid.UUID(first.json["draft_id"])
    with demo.app.app_context():
        db = demo.get_db()
        draft = db.execute("SELECT status, published_opdracht_id FROM naaf_job_drafts WHERE id=%s", (identifier,)).fetchone()
        assert draft["status"] == "concept" and draft["published_opdracht_id"] is None
        queue = db.execute("SELECT status FROM naaf_ai_jobs WHERE draft_id=%s", (identifier,)).fetchone()
        assert queue["status"] == "queued"
        assert db.execute("SELECT count(*) AS n FROM opdrachten").fetchone()["n"] == before


def test_private_storage_transaction(demo, monkeypatch):
    from io import BytesIO
    from werkzeug.datastructures import FileStorage
    import private_files

    monkeypatch.setenv("NAAF_DB_FILES", "1")
    demo.init_db()
    with demo.app.test_request_context("/"):
        db = demo.get_db()
        f = FileStorage(stream=BytesIO(b"%PDF-1.4 test"), filename="test.pdf")
        name, original = demo.save_private(f)
        db.rollback()
        assert private_files.read(db, name) is None
        f.stream.seek(0)
        name, original = demo.save_private(f)
        demo.commit_db(db)
    with demo.app.test_request_context("/"):
        db = demo.get_db()
        response = demo.private_download(name, original)
        assert b"".join(response.response) == b"%PDF-1.4 test"
        assert response.cache_control.no_store
        demo.delete_after_commit(name)
        demo.commit_db(db)
        assert private_files.read(db, name) is None


def test_compare_profiles_admin_only(demo):
    client = demo.app.test_client()
    assert client.get("/admin/vergelijk").status_code != 200
    with client.session_transaction() as state:
        state["is_admin"] = True
        state["csrf_token"] = "testing"
    assert client.get("/admin/vergelijk").status_code == 200
    from profile_review import compare

    job = dict(functiegebied="Monteur", eisen_json='["VCA"]')
    row = dict(functies_json='["Monteur"]', eis_antwoorden_json='[{"vraag":"VCA","antwoord":"Nee"}]')
    assert "1 van 1 eisen beantwoord" in compare(job, row, True)
    assert "Functie komt" in compare(job, row, True)


def test_fictional_test_draft_cannot_publish_or_send(demo):
    client = demo.app.test_client()
    with client.session_transaction() as s:
        s["is_admin"] = True
        s["csrf_token"] = "test-draft"
    subject = "[NAAF TEST] " + uuid.uuid4().hex
    route = client.post("/admin/inbox/import", data={
        "csrf_token": "test-draft", "subject": subject,
        "sender": "test@example.com", "body": "Fictieve testvacature.",
    }).location
    page = client.get(route)
    assert page.status_code == 200 and b"Fictieve testvacature: alleen controleren" in page.data
    fields = dict(csrf_token="test-draft", action="publish", confirm_review="yes",
                  titel=subject, functiegebied="Werkvoorbereider",
                  samenvatting="Fictieve opdracht", omschrijving="Plan het werk.", eisen="VCA")
    assert client.post(route, data=fields).status_code == 302
    assert client.post(route + "/reply", data=dict(csrf_token="test-draft", confirm_send="yes",
                       recipient="test@example.com", reply_subject="Test", reply_body="Test")).status_code == 302
    with demo.app.app_context():
        db = demo.get_db()
        assert db.execute("SELECT COUNT(*) AS n FROM opdrachten WHERE titel=%s", (subject,)).fetchone()["n"] == 0
        row = db.execute("SELECT d.status,d.private_fields FROM naaf_job_drafts d JOIN naaf_incoming_messages m ON d.message_id=m.id WHERE m.subject=%s", (subject,)).fetchone()
        assert row["status"] == "concept" and not row["private_fields"].get("reply_state")


def test_verlopen_opdracht_gaat_offline_zonder_verlies(demo):
    from operations import amsterdam_today, close_expired_jobs
    yesterday = (amsterdam_today() - timedelta(days=1)).isoformat()
    today = amsterdam_today().isoformat()
    with demo.app.app_context():
        db = demo.get_db()
        def create(name, deadline):
            row = db.execute(
                """INSERT INTO opdrachten(aangemaakt_op,titel,functiegebied,locatie,samenvatting,omschrijving,sollicitatie_deadline,actief)
                    VALUES ('2026-12-04',%s,'Elektromonteur','Haarlem','Test','Test',%s,true) RETURNING id""",
                (name, deadline),
            ).fetchone()
            return row["id"]
        expired = create("Verlopen testvacature", yesterday)
        open_today = create("Vandaag nog open testvacature", today)
        db.commit()
    c = demo.app.test_client()
    assert c.get(f"/opdrachten/{expired}").status_code == 410
    assert b"Verlopen testvacature" not in c.get("/opdrachten").data
    assert c.get(f"/opdrachten/{open_today}").status_code == 200
    with demo.app.app_context():
        db = demo.get_db()
        close_expired_jobs(db)
        close_expired_jobs(db)
        db.commit()
        assert db.execute("SELECT actief FROM opdrachten WHERE id=%s", (expired,)).fetchone()["actief"] is False
        assert db.execute("SELECT actief FROM opdrachten WHERE id=%s", (open_today,)).fetchone()["actief"] is True
        assert db.execute("SELECT count(*) AS n FROM naaf_notifications WHERE opdracht_id=%s AND kind='deadline'", (expired,)).fetchone()["n"] == 1
    assert c.get(f"/opdrachten/{expired}").status_code == 404
