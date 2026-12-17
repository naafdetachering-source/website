"""Regression tests for realistic vacancy emails, PDF-only intake and privacy."""
import base64
import io
from email.message import EmailMessage
from types import SimpleNamespace
import pytest
from pypdf import PdfWriter

from workflow import parse_eml, pdf_text, clean_intake_source, NO_ZZP

PDF = base64.b64decode("JVBERi0xLjQKJZOMi54gUmVwb3J0TGFiIEdlbmVyYXRlZCBQREYgZG9jdW1lbnQgKG9wZW5zb3VyY2UpCjEgMCBvYmoKPDwKL0YxIDIgMCBSIC9GMiAzIDAgUgo+PgplbmRvYmoKMiAwIG9iago8PAovQmFzZUZvbnQgL0hlbHZldGljYSAvRW5jb2RpbmcgL1dpbkFuc2lFbmNvZGluZyAvTmFtZSAvRjEgL1N1YnR5cGUgL1R5cGUxIC9UeXBlIC9Gb250Cj4+CmVuZG9iagozIDAgb2JqCjw8Ci9CYXNlRm9udCAvSGVsdmV0aWNhLUJvbGQgL0VuY29kaW5nIC9XaW5BbnNpRW5jb2RpbmcgL05hbWUgL0YyIC9TdWJ0eXBlIC9UeXBlMSAvVHlwZSAvRm9udAo+PgplbmRvYmoKNCAwIG9iago8PAovQ29udGVudHMgOCAwIFIgL01lZGlhQm94IFsgMCAwIDU5NS4yNzU2IDg0MS44ODk4IF0gL1BhcmVudCA3IDAgUiAvUmVzb3VyY2VzIDw8Ci9Gb250IDEgMCBSIC9Qcm9jU2V0IFsgL1BERiAvVGV4dCAvSW1hZ2VCIC9JbWFnZUMgL0ltYWdlSSBdCj4+IC9Sb3RhdGUgMCAvVHJhbnMgPDwKCj4+IAogIC9UeXBlIC9QYWdlCj4+CmVuZG9iago1IDAgb2JqCjw8Ci9QYWdlTW9kZSAvVXNlTm9uZSAvUGFnZXMgNyAwIFIgL1R5cGUgL0NhdGFsb2cKPj4KZW5kb2JqCjYgMCBvYmoKPDwKL0F1dGhvciAoYW5vbnltb3VzKSAvQ3JlYXRpb25EYXRlIChEOjIwMjYxMjE2MTgyMDU5KzAxJzAwJykgL0NyZWF0b3IgKGFub255bW91cykgL0tleXdvcmRzICgpIC9Nb2REYXRlIChEOjIwMjYxMjE2MTgyMDU5KzAxJzAwJykgL1Byb2R1Y2VyIChSZXBvcnRMYWIgUERGIExpYnJhcnkgLSBcKG9wZW5zb3VyY2VcKSkgCiAgL1N1YmplY3QgKHVuc3BlY2lmaWVkKSAvVGl0bGUgKEZpY3RpZXZlIHRlc3R2YWNhdHVyZSAtIE1haW50ZW5hbmNlIHBsYW5uZXIpIC9UcmFwcGVkIC9GYWxzZQo+PgplbmRvYmoKNyAwIG9iago8PAovQ291bnQgMSAvS2lkcyBbIDQgMCBSIF0gL1R5cGUgL1BhZ2VzCj4+CmVuZG9iago4IDAgb2JqCjw8Ci9GaWx0ZXIgWyAvQVNDSUk4NURlY29kZSAvRmxhdGVEZWNvZGUgXSAvTGVuZ3RoIDExNTEKPj4Kc3RyZWFtCkdhdG06OWxKY0cmQUA3LmJWOk9iWGYtMEtRWl1WIURMZU4lLFlFK0lLc251LkQyTC51LlA2OE5uTjJ1cVJiUUJvKCgiZVomRS5uUWswNFxbS18vXjVuIktuRFg1VVA2JHMzWiombSxibDpnWk9oKnNGMkhNX0tdKTkoRllmK2lvUWNNR2w0ck9XcjZ1TmU9JlMkVjhHdE0iM0JUIVh1czohdVtELVFrcztTPUl1QV1iYkAzOyU3ZFEsPT8oPWkwMi1LMT9DWFYjYU5KVDM+XigvYnE7VCckVzl1MTdYNSFLIkg5U0oiRENZRGReMEZWcD5pMilYP0NZKFVlWCRySj0mPUFgaCUlUV1LJVMyISxcRjdnQSdaNDhOXWtPO20rOy5RZ1tlY2xUZSVbcigna2wkUHNYTU5tREFaQGRmJHJyQVVDU3AyaVpkUzgpJUwyOlQ0KzNNJ3RsMSxgNzVGRWojYDYnODdMVFYtXCprRSEhRy9vPi5kVTYjVCMrJi0jO2YrXzY6blE8Vk9sRDdDVXQjcyEsSFpJOjRcbyMlbl1bKCEvakMwalNEMTxpPjw6Wk1TXjQlR21oODV1XWZtMCRKZjBQNmRBMSNpW3NfOCQ2YUhwcTppSmQqZXVNMiJpN0cyKzhrR15lTW46KEcxXGA/K0ZYakdhaVxpQ1JlZVM/JzM5IzFXaSNHMDIjbEU7I2wnT0cvUDMvTSs3SzxYPVtTb3EiJSYoKjpgLkVBXjRLMDB1V0NjKGM+S1FPNmVIQFw+N11dZXM3N1ZtL1g5bTRGW1FQdDJ1OjwmKVlnNGlJTWxbNU5db08ja1M2VEhGdSNeKWFcSSlfTi9fWkZBSi9XKlZiYTZhJy4raFkrKlIjaSdJbkslXmNvZT80bTZtVVJxTm1YSUdFXkZgUztvL2MraDpAU0BCcmQ/U2ZQVElscT5YTGhoRDpXa0FtOUMwL2YpbkdNSDNsIT5EMmwhNkdaNGFyTEQ8TCdZQmQ9KSZmcC1KKUZHT1Npbk9PJi1VLjVyTE5bIzhyRSdTUHIhSUUqRm5WRlUpcHVQJHE9SmNbYGVwVHBFLE9RNXI/TmxqIWBTUD5JLUFDSl4qcEo+Q1VoKFtkPVtvNyloV28nTStfYzw+VSE4LGVfJjBCSyxBTmotO004Ml06Yzk7QlJpci05NThTLj8jJWplNFEsKkQ8dWNSTztea0xyRWNbVjZLOj1CdEEiYVluVE5kITJmOic5VUkwQksxOjxyLVtmdVhAZk9gOkEkRztpPjZGQipRU2UmV0kva1AkZm5pLjVLdWxac0tHXiIsZjVlSmIuMTxdbW9IVHIiRHI1ZSlnRThHUUkiYilwUCI/NClxIyY7QllHVzVkW0hbJV5RMC1YYzMjR1BvSW1OUG80dTQ5KlM8UG1McUc9Tm9iZVUpUW11QjFeQ19oYDJPPFVWbWthMDxaQDhaO10tR14iclxXLzY2TDU7I2tnV3AyVV1pQF5GbF9ZKFg2Q2hwXDslZDs/N3FjOjopVzM7T0cqIypMJn4+ZW5kc3RyZWFtCmVuZG9iagp4cmVmCjAgOQowMDAwMDAwMDAwIDY1NTM1IGYgCjAwMDAwMDAwNjEgMDAwMDAgbiAKMDAwMDAwMDEwMiAwMDAwMCBuIAowMDAwMDAwMjA5IDAwMDAwIG4gCjAwMDAwMDAzMjEgMDAwMDAgbiAKMDAwMDAwMDUyNCAwMDAwMCBuIAowMDAwMDAwNTkyIDAwMDAwIG4gCjAwMDAwMDA4ODggMDAwMDAgbiAKMDAwMDAwMDk0NyAwMDAwMCBuIAp0cmFpbGVyCjw8Ci9JRCAKWzw5NjhhN2QwZDI0MWU3OWZlNmFlMDY2MDBjYWMzYjljYz48OTY4YTdkMGQyNDFlNzlmZTZhZTA2NjAwY2FjM2I5Y2M+XQolIFJlcG9ydExhYiBnZW5lcmF0ZWQgUERGIGRvY3VtZW50IC0tIGRpZ2VzdCAob3BlbnNvdXJjZSkKCi9JbmZvIDYgMCBSCi9Sb290IDUgMCBSCi9TaXplIDkKPj4Kc3RhcnR4cmVmCjIxODkKJSVFT0YK")


def test_mail_with_platform_instructions():
    text = """Senior Werkvoorbereider elektrotechniek
Locatie: Rotterdam, hybride (2 vaste dagen op locatie)
Startdatum: 04-01-2027
Einddatum: 01-12-2027; optie op verlenging: ja
36 uur per week
Eisen:
Mbo 4 elektrotechniek.
5 jaar ervaring als werkvoorbereider.
Deze functie is niet geschikt voor zzp’ers. Alleen medewerkers in loondienst via detachering.
Wensen:
VCA-VOL certificering is een pre.
CV (max 5 pagina's) in Word, inclusief geboortedatum.
All-in uurtarief (incl. reiskosten, excl. BTW): fictief EUR 98765.
De deadline voor aanbieden is uiterlijk 18-12-2026.
Met vriendelijke groet,
Fictieve testafzender
Testcontact: test@example.com"""
    public, private = clean_intake_source(text)
    for expected in ("2 vaste dagen", "04-01-2027", "01-12-2027", "optie op verlenging", "18-12-2026", "5 jaar", "loondienst", "VCA-VOL"):
        assert expected in public
    for secret in ("98765", "geboortedatum", "test@example.com", "Fictieve testafzender"):
        assert secret not in public and secret in private
    assert NO_ZZP.search(public)


def test_pdf_only_nested_attachment_and_text():
    mail = EmailMessage()
    mail["Subject"] = "Fictieve vacature PDF"
    mail["From"] = "test@example.com"
    mail.set_content("Zie bijgevoegde opdracht.\n\nMet vriendelijke groet,\nTestafzender")
    attachment = EmailMessage()
    attachment.set_content("Zie PDF")
    attachment.add_attachment(PDF, maintype="application", subtype="pdf", filename="opdracht.pdf")
    mail.make_mixed()
    mail.attach(attachment)
    parsed = parse_eml(mail.as_bytes())
    assert len(parsed["attachments"]) == 1
    name, payload = parsed["attachments"][0]
    assert name == "opdracht.pdf" and payload == PDF
    extracted = pdf_text(payload)
    public, private = clean_intake_source(extracted)
    assert "Maintenance planner" in public and "21-12-2026" in public
    assert "36 uur" in public and "VCA-certificaat" in public
    assert "98765" not in public and "98765" in private


def test_scan_without_text_requires_manual_review():
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    stream = io.BytesIO()
    writer.write(stream)
    with pytest.raises(ValueError, match="OCR"):
        pdf_text(stream.getvalue())


def test_pdf_with_blank_page_warns():
    writer = PdfWriter()
    writer.append(io.BytesIO(PDF))
    writer.add_blank_page(width=595, height=842)
    stream = io.BytesIO()
    writer.write(stream)
    warnings = []
    assert "Maintenance planner" in pdf_text(stream.getvalue(), warnings=warnings)
    assert any("2" in w and "scan" in w for w in warnings)


def test_ai_excludes_zzp_and_unknown_function(monkeypatch):
    import json
    from unittest.mock import Mock
    import groq
    monkeypatch.setenv("NAAF_SKIP_INIT", "1")
    import app
    monkeypatch.setattr(app, "GROQ_API_KEY", "synthetic")
    fake = Mock()
    fake.chat.completions.create.return_value = SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content=json.dumps({
            "titel": "Procesconsultant", "functiegebied": "Procesconsultant",
            "contractvorm": "ZZP, Detachering", "eisen": ["5 jaar ervaring"],
            "sollicitatie_deadline": "2026-12-18",
        })))
    ])
    monkeypatch.setattr(groq, "Groq", lambda **kwargs: fake)
    fields = app.ai_extract_opdracht("Senior procesconsultant. Geen zzp. Detachering.")
    assert fields["functiegebied"] == ""
    assert fields["contractvorm"] == "Detachering"
    assert fields["sollicitatie_deadline"] == "2026-12-18"


def test_source_guard_preserves_level_and_explicit_contract_restriction():
    from workflow import guard_ai_requirements
    data = {"omschrijving": "Je hebt een MBO 4 diploma in werktuigbouwkunde of elektrotechniek.",
            "eisen": ["Mbo 4 diploma werktuigbouwkunde", "VCA"],
            "contractvorm": "Detachering, ZZP"}
    source = "Mbo 4 werktuigbouwkunde of elektrotechniek. VCA. Detachering (geen zzp)."
    result = guard_ai_requirements(data, source)
    assert "diploma" not in result["omschrijving"]
    assert "MBO 4-niveau" in result["omschrijving"]
    assert "Mbo 4-niveau werktuigbouwkunde" in result["eisen"]
    assert "Geen zzp toegestaan." in result["eisen"]
    assert "VCA" in result["eisen"]
    assert result["contractvorm"] == "Detachering"


def test_source_guard_does_not_infer_contract_and_keeps_real_diploma():
    from workflow import guard_ai_requirements
    data = {"eisen": ["Mbo 4 diploma"], "contractvorm": "Detachering"}
    assert guard_ai_requirements(data, "Mbo 4 diploma vereist.")["eisen"] == ["Mbo 4 diploma"]
    assert data["contractvorm"] == ""
    data = {"eisen": [], "contractvorm": "Detachering, ZZP"}
    assert guard_ai_requirements(data, "Niet geschikt voor zzp’ers.")["contractvorm"] == ""
    assert data["eisen"] == ["Geen zzp toegestaan."]


def test_source_guard_does_not_pass_generic_unsupported_diploma():
    from workflow import guard_ai_requirements
    with pytest.raises(ValueError, match="diploma"):
        guard_ai_requirements({"eisen": ["Diploma verplicht"]}, "Ervaring met onderhoudsplanning.")

@pytest.mark.parametrize("source,expected", [
    ("2026-12-18", ("2026-12-18", "2026-12-17")),
    ("2027-01-01", ("2027-01-01", "2026-12-31")),
    ("2028-03-01", ("2028-03-01", "2028-02-29")),
    ("", ("", "")),
    ("onbekend", ("", "")),
])
def test_candidate_deadline_one_calendar_day_earlier(source, expected):
    from admin_workflow import candidate_deadline
    assert candidate_deadline(source) == expected


@pytest.mark.parametrize("line, expected", [
    ("De deadline voor aanbieden is uiterlijk 18-12-2026", "2026-12-18"),
    ("Sluitingsdatum: 04/01/2027", "2027-01-04"),
    ("Aanbieddeadline: 2027-01-01", "2027-01-01"),
    ("Startdatum 18-12-2026", ""),
    ("Deadline: 31-02-2027", ""),
])
def test_explicit_deadline_from_mail_or_pdf(line, expected):
    from admin_workflow import explicit_deadline
    assert explicit_deadline({"ai_source": line}) == (expected, False)
    assert explicit_deadline({"internal_source": line}) == (expected, False)


def test_different_source_deadlines_require_review():
    from admin_workflow import explicit_deadline
    assert explicit_deadline({"ai_source": "Deadline 18-12-2026", "internal_source": "Aanbieddatum 20-12-2026"}) == ("", True)
