"""Vacaturemails verwerken en kandidaten voorstellen. Geen automatische plaatsing."""

import email
import hashlib
import private_files
import html
import io
import json
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from email import policy
from html.parser import HTMLParser
from pathlib import Path
from psycopg.types.json import Jsonb
from werkzeug.utils import secure_filename

MAX_MESSAGE = 20 * 1024 * 1024
MAX_PDF = 8 * 1024 * 1024
MAX_TEXT = 120000
AI_SOURCE_LIMIT = 24000
PRIVATE_LINE = re.compile(
    r"\b(?:maximum\s*tarief|maximaal\s*tarief|tariefplafond|marge|brokerfee|platformfee|fee|inhuurvergoeding|contactpersoon|contactgegevens|contactadres|telefoon(?:nummer)?|mobiel(?:nummer)?|e-mailadres|e-mail|naam opdrachtgever|inkoopprijs|inschrijfinstructie|portal\s*link|aanbiedingsinstructie|interne\s*notitie)\b|[\w.+-]+@[\w.-]+\.[a-z]{2,}|https?://|(?:\+31[\s.-]?|0)[1-9](?:[\s.-]?\d){8}\b",
    re.I,
)
PUBLIC_TEXT = (
    "titel",
    "functiegebied",
    "locatie",
    "uren",
    "startdatum",
    "duur",
    "samenvatting",
    "omschrijving",
    "contractvorm",
    "ervaringsniveau",
    "werkvorm",
    "ploegendienst",
    "werktijden",
    "sollicitatie_deadline",
    "tarief_indicatie",
)
PUBLIC_LISTS = ("eisen", "wensen", "werkzaamheden", "certificaten")


class TextHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        if tag in {"p", "div", "li", "tr"}:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_text(value):
    p = TextHTML()
    p.feed(value)
    return "".join(p.parts).strip()


def parse_eml(raw: bytes) -> dict:
    """Lees een EML-bericht en geldige PDF-bijlagen, zonder HTML-scripts uit te voeren."""
    if len(raw) > MAX_MESSAGE:
        raise ValueError("De e-mail is groter dan 20 MB.")
    msg = email.message_from_bytes(raw, policy=policy.default)
    body = msg.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        text = body.get_content()
        if body.get_content_type() == "text/html":
            text = html_text(text)
    attachments, warnings = [], []
    # Walk nested multipart/related and multipart/mixed structures as well.
    # Do not descend into attached emails or treat their contents as vacancy PDFs.
    def attachment_parts(message):
        for part in message.iter_parts():
            if part.get_content_maintype() == 'multipart':
                yield from attachment_parts(part)
            elif (part.get_content_disposition() == 'attachment' or part.get_filename()
                  or part.get_content_type() == 'application/pdf'):
                yield part

    parts = attachment_parts(msg) if msg.is_multipart() else ([msg] if msg.get_content_type() == 'application/pdf' else [])
    for part in parts:
        name = secure_filename(part.get_filename() or "bijlage")
        data = part.get_payload(decode=True) or b""
        if part.get_content_type() == "application/pdf" or name.lower().endswith(
            ".pdf"
        ):
            if not data.startswith(b"%PDF-") or len(data) > MAX_PDF:
                warnings.append(
                    f"PDF {name} is ongeldig of groter dan 8 MB; handmatig controleren."
                )
            else:
                attachments.append((name, data))
        else:
            warnings.append(
                f"Bijlage {name} niet automatisch verwerkt; controleer de originele mail."
            )
    if len(attachments) > 12:
        warnings.append("Meer dan 12 PDF-bijlagen; controleer de overige bijlagen in Gmail.")
    if len(text) > MAX_TEXT:
        warnings.append("E-mailtekst ingekort; controleer de volledige bron in Gmail.")
    return {
        "subject": str(msg.get("Subject", ""))[:500],
        "sender": str(msg.get("From", ""))[:500],
        "message_id": str(msg.get("Message-ID", ""))[:500],
        "body": text[:MAX_TEXT],
        "attachments": attachments[:12],
        "warnings": warnings,
    }


def pdf_text(data: bytes, *, warnings=None) -> str:
    """Lees doorzoekbare PDF-tekst; scans gaan naar handmatige controle."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if len(reader.pages) > 80:
        raise ValueError("PDF bevat meer dan 80 pagina's.")
    pages = [(p.extract_text() or "") for p in reader.pages]
    result = "\n\n".join(pages)
    if not result.strip():
        raise ValueError("Geen doorzoekbare tekst; OCR of handmatige controle nodig.")
    if warnings is not None:
        missing = [str(i + 1) for i, page in enumerate(pages) if not page.strip()]
        if missing:
            warnings.append("Geen tekst op PDF-pagina(s) " + ", ".join(missing) + "; mogelijk scan, controleer handmatig.")
        if len(result) > MAX_TEXT:
            warnings.append("PDF-tekst ingekort; controleer de volledige bijlage.")
    return result[:MAX_TEXT]


def clean_source(text):
    """Scheid vermoedelijk vertrouwelijke regels. Dit is een heuristiek, geen anonimisering."""
    public, private = [], []
    for line in text.splitlines():
        (private if PRIVATE_LINE.search(line) else public).append(line)
    return "\n".join(public), "\n".join(private)


# Source-only filtering: do not confuse platform submission requirements with job requirements.
INTAKE_PRIVATE = re.compile(
    r"\b(?:all[ -]?in\s+uurtarief|uurtarief\s*\(incl|excl\.?\s*btw|geboortedatum|voorletters|cv\s*\(max|cv\s+in\s+word|geplande\s+vakanties|persoonlijke\s+motivatie\s+gericht)\b",
    re.I,
)
SIGNATURE_START = re.compile(r"^\s*(?:met\s+vriendelijke\s+groet(?:en)?|vriendelijke\s+groet(?:en)?|m\.v\.g\.)[\s,!]*$", re.I)
NO_ZZP = re.compile(r"\b(?:niet geschikt voor zzp(?:['’]ers)?|geen zzp(?:['’]ers)?|zzp(?:['’]ers)?\s+(?:is|zijn)\s+niet toegestaan)\b", re.I)


# Contract labels are only accepted when the source provides supporting wording.
CONTRACT_EVIDENCE = {
    "ZZP": re.compile(r"\b(?:zzp(?:['’]ers)?|freelanc\w*|zelfstandige(?:n)?(?: zonder personeel)?)\b", re.I),
    "Detachering": re.compile(r"\b(?:detacher\w*|gedetacheerd\w*|loondienst (?:via|bij|van) (?:een (?:ander|aanbiedend) )?(?:detacheerder|bureau|bedrijf|leverancier)|medewerkers (?:die )?in loondienst zijn van een bedrijf)\b", re.I),
    "Vaste aanstelling": re.compile(r"\b(?:vaste aanstelling|vast dienstverband|vast contract|onbepaalde tijd|rechtstreeks in dienst)\b", re.I),
}
NO_OTHER_CONTRACT = {
    "Detachering": re.compile(r"\b(?:geen detachering|detachering (?:is )?niet toegestaan)\b", re.I),
    "Vaste aanstelling": re.compile(r"\b(?:geen vaste aanstelling|geen vast dienstverband|geen vast contract)\b", re.I),
}

# An educational level is not evidence that a diploma or completed course is mandatory.
DIPLOMA_WORD = re.compile(r"\b(?:diploma\w*|gediplomeerd\w*|afgestudeerd\w*|afgerond(?:e)?\s+(?:(?:mbo|hbo|wo)(?:[ -]?[1-4])?[- ]+)?opleiding)\b", re.I)
LEVEL_DIPLOMA = re.compile(r"\b(mbo(?:[ -]?[1-4])?|hbo|wo)[ -]+diploma\b", re.I)
LEVEL_COMPLETED = re.compile(r"\bafgeronde?\s+(mbo(?:[ -]?[1-4])?|hbo|wo)[ -]+opleiding\b", re.I)


def guard_ai_requirements(data, source):
    """Preserve explicit contract exclusions and avoid inventing educational credentials."""
    if not DIPLOMA_WORD.search(source):
        def without_unsupported_diploma(value):
            if not isinstance(value, str):
                return value
            value = LEVEL_DIPLOMA.sub(lambda m: m.group(1) + "-niveau", value)
            value = LEVEL_COMPLETED.sub(lambda m: m.group(1) + "-niveau", value)
            if DIPLOMA_WORD.search(value):
                raise ValueError("AI noemt een diploma of afgeronde opleiding die niet in de bron staat.")
            return value
        for key in ("omschrijving", "samenvatting", "titel"):
            data[key] = without_unsupported_diploma(data.get(key))
        for key in PUBLIC_LISTS:
            if isinstance(data.get(key), list):
                data[key] = [without_unsupported_diploma(item) for item in data[key]]

    allowed = []
    proposed = str(data.get("contractvorm") or "").lower()
    for contract, evidence in CONTRACT_EVIDENCE.items():
        if contract.lower() not in proposed or not evidence.search(source):
            continue
        if contract == "ZZP" and NO_ZZP.search(source):
            continue
        if contract in NO_OTHER_CONTRACT and NO_OTHER_CONTRACT[contract].search(source):
            continue
        allowed.append(contract)
    data["contractvorm"] = ", ".join(allowed)
    if NO_ZZP.search(source):
        requirements = data.get("eisen")
        if not isinstance(requirements, list):
            requirements = []
        if not any(NO_ZZP.search(str(requirement)) for requirement in requirements):
            requirements.append("Geen zzp toegestaan.")
        data["eisen"] = requirements
    return data


def clean_intake_source(text):
    """Filter platform paperwork and signatures while preserving vacancy conditions."""
    public, private, signature = [], [], False
    for line in text.splitlines():
        if SIGNATURE_START.match(line):
            signature = True
        if signature or PRIVATE_LINE.search(line) or INTAKE_PRIVATE.search(line):
            private.append(line)
        else:
            public.append(line)
    return "\n".join(public), "\n".join(private)


def public_fields(data):
    """Accepteer alleen openbare vacaturevelden, nooit interne brongegevens."""
    if not isinstance(data, dict):
        return {}
    result = {
        k: str(data.get(k) or "").strip()[: (16000 if k == "omschrijving" else 2000)]
        for k in PUBLIC_TEXT
    }
    for k in PUBLIC_LISTS:
        v = data.get(k, [])
        if isinstance(v, str):
            v = v.splitlines()
        result[k] = (
            [str(x).strip()[:500] for x in v[:40] if isinstance(x, str) and x.strip()]
            if isinstance(v, list)
            else []
        )
    for k in ("tarief_uur", "salaris_max", "uren_min"):
        try:
            n = int(data.get(k))
            result[k] = n if 0 <= n <= 1000000 else None
        except (ValueError, TypeError):
            result[k] = None
    return result


def import_message(db, parsed, upload_dir, source_name="Vacature-inbox"):
    """Sla bron en vacatureconcept samen op; dubbele mails maken geen extra concept."""
    # Een hash van de inhoud detecteert dezelfde mail, ook bij opnieuw doorsturen.
    body = str(parsed.get("body") or "")[:MAX_TEXT]
    attachments = parsed.get("attachments") or []
    warnings = list(parsed.get("warnings") or [])
    digest = hashlib.sha256()
    digest.update(str(parsed.get("subject") or "").strip().encode())
    digest.update(body.strip().encode())
    for name, payload in attachments:
        digest.update(hashlib.sha256(payload).digest())
    content_hash = digest.hexdigest()
    source = db.execute(
        "INSERT INTO naaf_sources (id,name,kind,active) VALUES (%s,%s,%s,true) ON CONFLICT(name) DO UPDATE SET name=EXCLUDED.name RETURNING id",
        (uuid.uuid4(), source_name, "email" if parsed.get("message_id") else "manual"),
    ).fetchone()
    msg_id, draft_id = uuid.uuid4(), uuid.uuid4()
    msg = db.execute(
        """INSERT INTO naaf_incoming_messages
      (id,source_id,external_message_id,subject,sender,received_at,body_text,ingestion_state,content_hash)
      VALUES (%s,%s,%s,%s,%s,now(),%s,'review',%s)
      ON CONFLICT DO NOTHING RETURNING id""",
        (
            msg_id,
            source["id"],
            parsed.get("message_id") or None,
            parsed.get("subject", "")[:500],
            parsed.get("sender", "")[:500],
            body,
            content_hash,
        ),
    ).fetchone()
    if not msg:
        existing = db.execute(
            "SELECT id FROM naaf_incoming_messages WHERE content_hash=%s OR (source_id=%s AND external_message_id=%s) LIMIT 1",
            (content_hash, source["id"], parsed.get("message_id") or None),
        ).fetchone()
        if not existing:
            raise ValueError("Dubbel bericht kon niet betrouwbaar worden gekoppeld.")
        draft = db.execute(
            "SELECT id FROM naaf_job_drafts WHERE message_id=%s ORDER BY version DESC LIMIT 1",
            (existing["id"],),
        ).fetchone()
        return (draft["id"] if draft else None), False
    combined = [body]
    created = []
    try:
        for name, payload in attachments[:12]:
            filename = uuid.uuid4().hex + ".pdf"
            if private_files.enabled():
                private_files.put(db, filename, payload)
            else:
                path = Path(upload_dir) / filename
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(payload)
                created.append(path)
            attachment_id = uuid.uuid4()
            try:
                pdf_warnings = []
                extracted = pdf_text(payload, warnings=pdf_warnings)
                warnings.extend(f"PDF {name}: {warning}" for warning in pdf_warnings)
                status = "review" if pdf_warnings else "extracted"
                combined.append(extracted)
            except Exception:
                extracted, status = "", "review"
                warnings.append(f"PDF {name} vereist handmatige extractie.")
            db.execute(
                """INSERT INTO naaf_source_attachments
              (id,message_id,original_name,storage_path,mime_type,size_bytes,sha256,extracted_text,extraction_status,document_kind)
              VALUES (%s,%s,%s,%s,'application/pdf',%s,%s,%s,%s,'unknown')""",
                (
                    attachment_id,
                    msg_id,
                    secure_filename(name)[:255] or "bijlage.pdf",
                    filename,
                    len(payload),
                    hashlib.sha256(payload).hexdigest(),
                    extracted,
                    status,
                ),
            )
        # Filter each document separately: an email signature must not swallow a PDF.
        filtered = [clean_intake_source(part) for part in combined]
        clean = "\n\n".join(part[0] for part in filtered)
        private = "\n\n".join(part[1] for part in filtered if part[1])
        if len(clean) > AI_SOURCE_LIMIT:
            warnings.append("De bron is langer dan de AI-invoerlimiet; controleer het concept tegen alle oorspronkelijke bronstukken.")
        clean, private = clean[:MAX_TEXT], private[:MAX_TEXT]
        if private:
            warnings.append(
                "Mogelijk vertrouwelijke bronregels zijn apart gehouden. Controleer ook het concept zelf."
            )
        warnings.append(
            "Controleer bron, eisen, deadline en vertrouwelijke informatie vóór publicatie."
        )
        db.execute(
            """INSERT INTO naaf_job_drafts
          (id,message_id,version,public_fields,private_fields,validation_warnings,status)
          VALUES (%s,%s,1,%s,%s,%s,'concept')""",
            (
                draft_id,
                msg_id,
                Jsonb({}),
                Jsonb({"internal_source": private, "notes": "", "ai_source": clean}),
                Jsonb(warnings),
            ),
        )
        return draft_id, True
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise


def as_list(value):
    if isinstance(value, list):
        return [str(x) for x in value]
    try:
        data = json.loads(value or "[]")
        return [str(x) for x in data] if isinstance(data, list) else []
    except (ValueError, TypeError):
        return []


def today_available(person, today=None):
    """Alleen bevestigde hotlist-professionals die nu beschikbaar zijn komen in aanmerking."""
    today = today or date.today()
    confirmed = person.get("available_confirmed_at")
    # Explicit, fresh confirmation; missing date or stale availability must not qualify.
    if not person.get("hotlist") or not confirmed:
        return False
    if isinstance(confirmed, datetime):
        confirmed = confirmed.date()
    try:
        available = date.fromisoformat(str(person.get("beschikbaarheid") or ""))
    except ValueError:
        return False
    return available <= today and confirmed >= today - timedelta(days=30)


def words(s):
    return set(re.findall(r"[a-z0-9]+", str(s or "").lower()))


def score_candidate(job, person, today=None):
    """Bereken de uitlegbare matchscore; retourneer None bij een harde mismatch."""
    """A rule score, not a calibrated probability. Never use name, age, photo or protected traits."""
    if not today_available(person, today):
        return None
    reasons, score, known = [], 0, 0
    contract = str(job.get("contractvorm") or "").lower()
    pref = person.get("voorkeur") or "beide"
    if contract and pref != "beide" and pref not in contract:
        return None
    if contract and pref != "beide":
        score += 12
        known += 12
        reasons.append("Contractvorm past bij de opgegeven voorkeur.")
    elif contract:
        score += 12
        known += 12
        reasons.append("Kandidaat staat open voor beide contractvormen.")
    else:
        reasons.append("Contractvorm moet nog bevestigd worden.")
    funcs = words(person.get("desired_functions"))
    target = words(job.get("functiegebied"))
    disciplines = {"elektrotechniek": "elektrotechniek", "werktuigbouwkunde": "werktuigbouwkunde"}
    job_disc = {d for d in disciplines if d in target}
    person_disc = {d for d in disciplines if d in funcs}
    if target and funcs and job_disc and person_disc and not (job_disc & person_disc):
        # E en W zijn verschillende vakmensen: geen functiepunten, wel zichtbaar maken.
        known += 30
        reasons.append(
            "Andere discipline: opdracht vraagt "
            + "/".join(sorted(job_disc))
            + ", kandidaat zoekt "
            + "/".join(sorted(person_disc))
            + "."
        )
    elif target and funcs:
        known += 30
        ratio = len(target & funcs) / len(target)
        score += round(30 * ratio)
        reasons.append(
            "Gewenste functie komt overeen."
            if ratio == 1
            else "Functievoorkeur wijkt geheel of gedeeltelijk af."
        )
    elif job.get("sector") and person.get("vakgebied") in (
        job.get("sector"),
        "Beide specialisaties",
    ):
        score += 15
        known += 15
        reasons.append("Vakgebied sluit aan; concrete functie moet worden bevestigd.")
    else:
        reasons.append("Functievoorkeur ontbreekt of is nog niet bevestigd.")
    req_hours = job.get("uren_min")
    min_hours, max_hours = person.get("hours_min"), person.get("hours_max")
    if req_hours and max_hours and req_hours > max_hours:
        return None
    if req_hours and min_hours and max_hours:
        known += 18
        # The vacancy may allow more than its minimum, so only reject when minimum exceeds maximum.
        if min_hours <= req_hours <= max_hours:
            score += 18
            reasons.append("Minimale opdrachturen vallen binnen de voorkeur.")
        else:
            score += 8
            reasons.append("Exact aantal beschikbare uren nog afstemmen.")
    else:
        reasons.append("Uren zijn nog niet volledig vastgelegd.")
    regions = [
        s.strip().lower()
        for s in re.split("[,;\n]", str(person.get("desired_regions") or ""))
        if s.strip()
    ]
    loc = str(job.get("locatie") or "").lower()
    mode = job.get("werkvorm") or ""
    if mode == "Remote":
        score += 18
        known += 18
        reasons.append("Opdracht is op afstand.")
    elif regions and loc:
        known += 18
        matching = any(
            re.search(r"\b" + re.escape(region) + r"\b", loc) for region in regions
        )
        if matching:
            score += 18
            reasons.append("Opdracht ligt in een opgegeven voorkeursregio.")
        else:
            reasons.append(
                "Regio komt niet overeen; reisafstand moet handmatig worden gecontroleerd."
            )
    else:
        reasons.append("Woon-werkafstand of gewenste regio is niet bevestigd.")
    if person.get("max_distance_km") is not None and mode != "Remote":
        distance = person.get("distance_km")
        estimated = person.get("distance_source") == "estimate"
        if (
            distance is not None
            and distance > person["max_distance_km"]
            and not estimated
        ):
            return None
        if distance is not None:
            if estimated:
                reasons.append(
                    f"Indicatieve autoreis tussen plaatscentra: {distance} km, gewenst maximaal {person['max_distance_km']} km. Controleer de echte route."
                )
                if distance > person["max_distance_km"]:
                    score = max(0, score - 12)
            else:
                reasons.append(
                    f"Gecontroleerde reisafstand {distance} km, binnen maximum {person['max_distance_km']} km."
                )
        else:
            reasons.append(
                f"Maximaal {person['max_distance_km']} km gewenst; werkelijke routeafstand nog controleren."
            )
    desired = person.get("desired_work_mode")
    if desired and mode:
        known += 7
        if desired == mode or desired == "Geen voorkeur":
            score += 7
            reasons.append("Werkvorm past.")
        else:
            reasons.append("Werkvorm wijkt af.")
    shifts = person.get("shift_preference")
    job_shift = job.get("ploegendienst")
    if shifts == "nee" and job_shift == "ja":
        return None
    required = as_list(job.get("certificaten_json")) + as_list(job.get("eisen_json"))
    tags = as_list(person.get("tags_json"))
    if required and tags:
        known += 15
        hit = sum(
            any(words(t) and words(t).issubset(words(req)) for t in tags)
            for req in required
        )
        score += round(15 * hit / len(required))
        reasons.append(
            f"{hit} van {len(required)} eisen/certificaten hebben een aanwijzing in de profiel-tags; verifieer bewijs."
        )
    else:
        reasons.append("Eisen en certificaten zijn nog niet volledig bewezen.")
    if (
        job.get("tarief_uur")
        and person.get("min_hourly_rate")
        and person["min_hourly_rate"] > job["tarief_uur"]
    ):
        return None
    if (
        job.get("salaris_max")
        and person.get("min_salary")
        and person["min_salary"] > job["salaris_max"]
    ):
        return None
    reasons.insert(0, "Per direct beschikbaar volgens de recent bevestigde hotlist.")
    return {
        "person": person,
        "score": min(100, score),
        "coverage": min(100, known),
        "reasons": reasons[:14],
    }


def top_four(job, people, today=None):
    """Maximaal vier passende professionals, aflopend op geschiktheid."""
    matches = [m for p in people if (m := score_candidate(job, p, today)) is not None]
    return sorted(
        matches, key=lambda m: (-m["score"], -m["coverage"], m["person"]["id"])
    )[:4]
