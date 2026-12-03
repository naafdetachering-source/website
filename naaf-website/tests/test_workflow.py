import io
import os
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
import pytest
from werkzeug.datastructures import FileStorage
from pypdf import PdfWriter
from workflow import (
    parse_eml,
    clean_source,
    public_fields,
    top_four,
    today_available,
    score_candidate,
)
from security import safe_next, safe_link, validate_upload, store_upload


def test_mail_body_and_pdf():
    pdf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=250)
    writer.write(pdf)
    msg = EmailMessage()
    msg["From"] = "source@example.com"
    msg["Subject"] = "Werkvoorbereider"
    msg.set_content("Werkvoorbereider\nMaximumtarief: 80\n")
    msg.add_attachment(
        pdf.getvalue(), maintype="application", subtype="pdf", filename="opdracht.pdf"
    )
    d = parse_eml(msg.as_bytes())
    assert d["sender"] == "source@example.com"
    assert d["attachments"][0][0] == "opdracht.pdf"
    public, private = clean_source(d["body"])
    assert (
        "Werkvoorbereider" in public
        and "Maximumtarief" in private
        and "80" not in public
    )


def test_html_and_no_scripts():
    msg = EmailMessage()
    msg.set_content(
        "<html><script>leak()</script><p>Monteur</p></html>", subtype="html"
    )
    assert parse_eml(msg.as_bytes())["body"].strip() == "Monteur"


def test_unknown_fields_and_private_excluded():
    p = public_fields(
        {
            "titel": "Monteur",
            "eisen": "VCA\nNEN 3140",
            "private_fields": {"secret": "x"},
            "reply_draft": "x",
            "uren_min": "36",
        }
    )
    assert p["eisen"] == ["VCA", "NEN 3140"] and p["uren_min"] == 36
    assert "private_fields" not in p and "reply_draft" not in p


TODAY = date(2026, 12, 3)


def person(i=1, **overrides):
    return {
        "id": i,
        "naam": "Dummy",
        "hotlist": True,
        "beschikbaarheid": "2026-12-03",
        "available_confirmed_at": datetime(2026, 12, 3, tzinfo=timezone.utc),
        "desired_functions": "Elektromonteur",
        "desired_regions": "Haarlem",
        "max_distance_km": 30,
        "distance_km": 10,
        "hours_min": 32,
        "hours_max": 40,
        "desired_work_mode": "Op locatie",
        "voorkeur": "detachering",
        "tags_json": '["VCA"]',
        **overrides,
    }


JOB = {
    "functiegebied": "Elektromonteur",
    "locatie": "Haarlem",
    "uren_min": 36,
    "werkvorm": "Op locatie",
    "contractvorm": "Detachering",
    "eisen_json": '["VCA"]',
}


def test_top_four_and_excludes_unavailable():
    p = [person(i) for i in range(1, 8)] + [
        person(8, hotlist=False),
        person(9, beschikbaarheid="2026-12-10"),
        person(10, available_confirmed_at=datetime(2026, 9, 1, tzinfo=timezone.utc)),
    ]
    assert [m["person"]["id"] for m in top_four(JOB, p, TODAY)] == [1, 2, 3, 4]
    assert all(len(m["reasons"]) <= 14 for m in top_four(JOB, p, TODAY))


@pytest.mark.parametrize(
    "override",
    [
        {"distance_km": 31},
        {"hours_max": 24},
        {"voorkeur": "zzp"},
        {"beschikbaarheid": None},
        {"available_confirmed_at": None},
    ],
)
def test_exclude_incompatible(override):
    assert score_candidate(JOB, person(**override), TODAY) is None


def test_missing_distance_not_invented():
    m = score_candidate(JOB, person(distance_km=None), TODAY)
    assert any("routeafstand nog controleren" in r for r in m["reasons"])


@pytest.mark.parametrize(
    "value",
    ["https://example.com", "//example.com", "/\\evil.com", "/\n/evil.com", None],
)
def test_safe_redirect(value):
    assert safe_next(value, "/admin/account") == "/admin/account"


def test_safe_link_and_upload(tmp_path):
    assert safe_link("javascript:alert(1)") == ""
    assert safe_link("https://example.com/profiel")
    bad = FileStorage(stream=io.BytesIO(b"<html>fake</html>"), filename="cv.pdf")
    assert not validate_upload(bad, {"pdf"})
    good = FileStorage(stream=io.BytesIO(b"%PDF-1.7\n"), filename="../../cv.pdf")
    assert validate_upload(good, {"pdf"})
    key, name = store_upload(good, tmp_path)
    assert name == "cv.pdf" and (tmp_path / key).stat().st_mode & 0o777 == 0o600


def test_templates_and_private_routes(monkeypatch):
    monkeypatch.setenv("NAAF_SKIP_INIT", "1")
    import app

    for name in app.app.jinja_env.list_templates():
        app.app.jinja_env.get_template(name)
    client = app.app.test_client()
    for path in (
        "/admin/inbox",
        "/admin/hotlist",
        "/admin/opdrachten/1/matching",
        "/professional/voorkeuren",
    ):
        r = client.get(path)
        assert r.status_code == 302 and "/admin/login" in r.location
    assert client.post("/admin/inbox/import").status_code == 400


def test_centered_public_forms_and_privacy_link(monkeypatch):
    monkeypatch.setenv("NAAF_SKIP_INIT", "1")
    import app

    c = app.app.test_client()
    for path in ("/voor-professionals", "/voor-bedrijven"):
        r = c.get(path)
        assert r.status_code == 200
        assert b"intake-centered" in r.data and b"intake-card" in r.data
        assert b'<h1 class="intake-heading">' in r.data
        assert b"privacyverklaring" in r.data and b"csrf_token" in r.data


def test_retry_delay_and_rate_limit():
    from ai_queue import retry_delay

    assert retry_delay(1) == 120
    assert retry_delay(4) == 960
    assert retry_delay(8) == 3600
    assert retry_delay(2, 7200) == 7200
    assert retry_delay(1, "unknown") == 120


def test_private_source_more_contact_patterns():
    from workflow import clean_source

    safe, private = clean_source(
        "Monteur gezocht\nBel +31 6 12345678\nContactgegevens: voorbeeld\nMaximumtarief 90"
    )
    assert safe == "Monteur gezocht"
    assert "12345678" in private and "Maximumtarief" in private
