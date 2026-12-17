"""Flask admin-only vacancy intake, review, reply drafts and candidate preferences."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from email.utils import parseaddr
import json
import re
from flask import Blueprint, request, render_template, redirect, url_for, flash, abort
from psycopg.types.json import Jsonb
from workflow import (
    parse_eml,
    import_message,
    public_fields,
    top_four,
    today_available,
    clean_source,
    PUBLIC_TEXT,
    PUBLIC_LISTS,
    MAX_PDF,
    MAX_MESSAGE,
)
from security import safe_original


def is_test_subject(subject):
    return str(subject or "").strip().upper().startswith("[NAAF TEST")


def candidate_deadline(source_deadline):
    """Platformdeadline blijft intern; kandidaten krijgen één kalenderdag minder."""
    if not source_deadline:
        return "", ""
    try:
        source_date = date.fromisoformat(str(source_deadline))
        return source_date.isoformat(), (source_date - timedelta(days=1)).isoformat()
    except (ValueError, OverflowError):
        return "", ""


OFFER_DEADLINE = re.compile(
    r"(?i)\b(?:aanbieddeadline|aanbiedingsdeadline|aanbieddatum|sollicitatiedeadline|deadline(?:\s+voor)?\s+aanbieden|uiterste\s+(?:aanbieddatum|reactiedatum|inschrijfdatum)|sluitingsdatum|reactiedeadline|deadline|reageren\s+(?:uiterlijk|voor|vóór))\b"
)
SOURCE_DATE = re.compile(r"(?<!\d)(?:\d{4}-\d{2}-\d{2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})(?!\d)")


def explicit_deadline(private):
    """Read labelled dates from email and PDF text; conflicting dates need review."""
    dates = set()
    for line in (str(private.get("ai_source") or "") + "\n" +
                 str(private.get("internal_source") or "")).splitlines():
        label = OFFER_DEADLINE.search(line)
        if not label:
            continue
        for match in SOURCE_DATE.finditer(line[label.end():]):
            raw = match.group()
            try:
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                    parsed = date.fromisoformat(raw)
                else:
                    day, month, year = map(int, re.split(r"[-/.]", raw))
                    parsed = date(year, month, day)
            except ValueError:
                continue
            dates.add(parsed.isoformat())
    return next(iter(dates)) if len(dates) == 1 else "", len(dates) > 1


def generate_draft(db, draft_id, ai_extract, ai_error, automatic=False):
    """Update an unapproved draft. AI receives only the filtered vacancy source."""
    draft = db.execute(
        "SELECT * FROM naaf_job_drafts WHERE id=%s FOR UPDATE", (draft_id,)
    ).fetchone()
    if not draft or draft["status"] not in (
        ("concept",) if automatic else ("concept", "review")
    ):
        return False
    private = dict(draft["private_fields"])
    try:
        if not private.get("ai_source", "").strip():
            raise ValueError("Geen openbare brontekst beschikbaar.")
        result = ai_extract(private["ai_source"])
        extracted = public_fields(result)
        if not isinstance(result, dict):
            raise ValueError("Ongeldige AI-uitvoer.")
        reply = str(result.get("reply_draft") or "").strip()[:2500]
        if reply and not private.get("reply_state") and not private.get("reply_draft"):
            private["reply_draft"] = reply
        # Private-like lines in generated output are never proposed for publishing.
        for key in PUBLIC_TEXT:
            extracted[key] = clean_source(extracted[key])[0]
        for key in PUBLIC_LISTS:
            extracted[key] = [x for x in extracted[key] if not clean_source(x)[1]]
        # Commercial fields always require explicit admin entry.
        extracted.update(tarief_indicatie="", tarief_uur=None, salaris_max=None)
        warnings = list(draft["validation_warnings"])
        # Re-evaluating a draft must not accumulate stale contract warnings.
        contract_warning = "Contractvorm onbekend of niet vermeld: controleer bij de opdrachtgever of zzp en/of detachering is toegestaan."
        warnings = [warning for warning in warnings if warning != contract_warning]
        if not extracted.get("contractvorm"):
            warnings.append(contract_warning)
        if not extracted.get("functiegebied"):
            warnings.append("Geen passend functiegebied gevonden. Controleer of deze opdracht binnen de NAAF-specialisaties valt; kies geen willekeurige categorie.")
        # De datum uit het platform is de brondeadline; nooit direct publiceren.
        # We rekenen één kalenderdag af in Python, niet in de AI.
        warnings = [w for w in warnings if not str(w).startswith((
            "Interne aanbieddeadline:", "De bron noemt een aanbieddeadline.",
            "Aanbieddeadline kon niet worden vastgesteld."
        ))]
        explicit, conflicting = explicit_deadline(private)
        # Alleen een eenduidige, gelabelde datum uit de bron is automatisch beslissend.
        original, candidate = candidate_deadline(explicit)
        private["aanbieddeadline"] = original
        extracted["sollicitatie_deadline"] = candidate
        if original:
            warnings.append(f"Interne aanbieddeadline: {original}. Sollicitatiedeadline voor kandidaten: {candidate} (één kalenderdag eerder).")
        elif conflicting or result.get("sollicitatie_deadline") or OFFER_DEADLINE.search(str(private.get("ai_source") or "") + "\n" + str(private.get("internal_source") or "")):
            warnings.append("Aanbieddeadline kon niet worden vastgesteld. Controleer de bron en vul een kandidaatdeadline in die één kalenderdag eerder ligt.")
        if not extracted.get("titel") or not extracted.get("eisen"):
            warnings.append("Onvolledige extractie; vul ontbrekende velden zelf in.")
        db.execute(
            """UPDATE naaf_job_drafts SET public_fields=%s,private_fields=%s,validation_warnings=%s,status='review'
            WHERE id=%s""",
            (Jsonb(extracted), Jsonb(private), Jsonb(warnings), draft_id),
        )
        return True
    except (ai_error, ValueError, TypeError, KeyError) as exc:
        if automatic:
            if isinstance(exc, ai_error):
                raise
            raise ai_error("Ongeldige bron of AI-uitvoer.") from exc
        warnings = list(draft["validation_warnings"])
        msg = "AI kon geen concept invullen. Controleer AI-configuratie of vul handmatig in."
        if msg not in warnings:
            warnings.append(msg)
        db.execute(
            "UPDATE naaf_job_drafts SET validation_warnings=%s,status='review' WHERE id=%s",
            (Jsonb(warnings), draft_id),
        )
        return False


def preference_input(form):
    """Valideer werkvoorkeuren, uren, reisafstand en gewenste beloning."""

    def nonnegative(key, maximum, minimum=0):
        val = form.get(key, "").strip()
        if not val:
            return None
        n = int(val)
        if not minimum <= n <= maximum:
            raise ValueError(f"Ongeldige waarde voor {key}.")
        return n

    values = {
        "desired_functions": form.get("desired_functions", "").strip()[:1000],
        "desired_regions": form.get("desired_regions", "").strip()[:1000],
        "max_distance_km": nonnegative("max_distance_km", 500),
        "hours_min": nonnegative("hours_min", 60, 1),
        "hours_max": nonnegative("hours_max", 60, 1),
        "desired_work_mode": form.get("desired_work_mode", ""),
        "shift_preference": form.get("shift_preference", ""),
        "min_hourly_rate": nonnegative("min_hourly_rate", 100000),
        "min_salary": nonnegative("min_salary", 1000000),
    }
    if values["desired_work_mode"] not in (
        "",
        "Op locatie",
        "Hybride",
        "Remote",
        "Geen voorkeur",
    ):
        raise ValueError("Ongeldige werkvorm.")
    if values["shift_preference"] not in ("", "ja", "nee"):
        raise ValueError("Ongeldige ploegendienst.")
    if (
        values["hours_min"]
        and values["hours_max"]
        and values["hours_min"] > values["hours_max"]
    ):
        raise ValueError("Minimumuren zijn hoger dan maximumuren.")
    return values


def register_workflow(
    app,
    *,
    get_db,
    admin_required,
    professional_required,
    commit_db,
    ai_extract,
    ai_error,
    functions,
    sector_for,
    admin_email,
    upload_dir,
    private_download,
    send_email=None,
):
    # Dit Blueprint groepeert de beheerpagina’s van de inbox, matching en hotlist.
    bp = Blueprint("workflow", __name__)

    @bp.route("/admin/inbox")
    @admin_required
    def inbox():
        """Beheer-overzicht met conceptvacatures en hun AI-verwerkingsstatus."""
        drafts = (
            get_db()
            .execute(
                """SELECT d.id,d.status,d.public_fields,d.created_at,d.published_opdracht_id,m.subject,m.sender,j.status AS ai_status,j.attempts AS ai_attempts
            FROM naaf_job_drafts d LEFT JOIN naaf_incoming_messages m ON m.id=d.message_id LEFT JOIN naaf_ai_jobs j ON j.draft_id=d.id
            ORDER BY d.created_at DESC LIMIT 100"""
            )
            .fetchall()
        )
        return render_template("admin_inbox.html", drafts=drafts)

    @bp.route("/admin/inbox/import", methods=["POST"])
    @admin_required
    def import_vacancy():
        """Importeer een bronbericht; publiceer nooit tijdens het importeren."""
        db = get_db()
        form = request.form
        try:
            eml = request.files.get("email_file")
            if eml and eml.filename:
                parsed = parse_eml(eml.read(MAX_MESSAGE + 1))
            else:
                parsed = {
                    "subject": form.get("subject", "")[:500],
                    "sender": form.get("sender", "")[:500],
                    "body": form.get("body", ""),
                    "attachments": [],
                }
            for file in request.files.getlist("pdfs"):
                if not file or not file.filename:
                    continue
                payload = file.read(MAX_PDF + 1)
                if len(payload) > MAX_PDF or not payload.startswith(b"%PDF-"):
                    raise ValueError("Kies een geldige PDF van maximaal 8 MB.")
                parsed["attachments"].append((safe_original(file.filename), payload))
            if not parsed.get("body", "").strip() and not parsed["attachments"]:
                raise ValueError("Voeg een e-mail, tekst of PDF toe.")
            draft, created = import_message(db, parsed, upload_dir)
            commit_db(db)
            if created and form.get("analyseer") == "ja":
                generate_draft(db, draft, ai_extract, ai_error)
                commit_db(db)
            flash(
                (
                    "Concept ontvangen."
                    if created
                    else "Deze vacature stond al in de inbox."
                ),
                "admin-success",
            )
            return redirect(url_for("workflow.draft", draft_id=draft))
        except ValueError as exc:
            db.rollback()
            flash(str(exc), "admin-error")
            return redirect(url_for("workflow.inbox"))

    def get_draft(draft_id, lock=False):
        db = get_db()
        d = db.execute(
            """SELECT d.*,m.subject,m.sender,m.body_text,m.received_at
          FROM naaf_job_drafts d LEFT JOIN naaf_incoming_messages m ON m.id=d.message_id
          WHERE d.id=%s"""
            + (" FOR UPDATE OF d" if lock else ""),
            (draft_id,),
        ).fetchone()
        if not d:
            abort(404)
        return d

    @bp.route("/admin/inbox/<uuid:draft_id>", methods=["GET", "POST"])
    @admin_required
    def draft(draft_id):
        """Toon bron en concept; verwerk opslaan, afwijzen of expliciet publiceren."""
        db = get_db()
        d = get_draft(draft_id, request.method == "POST")
        if request.method == "POST":
            if d["status"] not in ("concept", "review"):
                flash("Dit concept is al afgehandeld.", "admin-error")
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            action = request.form.get("action", "save")
            if action == "generate":
                generate_draft(db, draft_id, ai_extract, ai_error)
                commit_db(db)
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            if action == "reject":
                db.execute(
                    "UPDATE naaf_job_drafts SET status='rejected',reviewed_by_admin=%s,reviewed_at=now() WHERE id=%s",
                    (admin_email, draft_id),
                )
                commit_db(db)
                return redirect(url_for("workflow.inbox"))
            fields = public_fields(dict(request.form))
            private = dict(d["private_fields"])
            private["notes"] = request.form.get("private_notes", "")[:12000]

            if action == "save":
                db.execute(
                    "UPDATE naaf_job_drafts SET public_fields=%s,private_fields=%s,status='review' WHERE id=%s",
                    (Jsonb(fields), Jsonb(private), draft_id),
                )
                commit_db(db)
                flash("Concept bewaard; nog niet gepubliceerd.", "admin-success")
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            if action != "publish":
                abort(400)
            if is_test_subject(d["subject"]):
                flash("Testvacatures mogen niet worden gepubliceerd.", "admin-error")
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            if request.form.get("confirm_review") != "yes":
                flash(
                    "Bevestig dat je bron, vertrouwelijke informatie en vacature hebt gecontroleerd.",
                    "admin-error",
                )
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            if fields["functiegebied"] not in functions or not all(
                fields[k] for k in ("titel", "samenvatting", "omschrijving", "eisen")
            ):
                flash(
                    "Vul titel, technische functie, samenvatting, omschrijving en minstens één eis in.",
                    "admin-error",
                )
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            if fields["sollicitatie_deadline"]:
                try:
                    deadline = date.fromisoformat(fields["sollicitatie_deadline"])
                except ValueError:
                    deadline = None
                if deadline is None or deadline < datetime.now(ZoneInfo("Europe/Amsterdam")).date():
                    flash(
                        "Deadline moet een geldige toekomstige datum zijn.",
                        "admin-error",
                    )
                    return redirect(url_for("workflow.draft", draft_id=draft_id))
            explicit, conflicting = explicit_deadline(private)
            original, latest_candidate = candidate_deadline(explicit or private.get("aanbieddeadline"))
            if original and (not fields["sollicitatie_deadline"] or fields["sollicitatie_deadline"] > latest_candidate):
                flash("De sollicitatiedeadline moet uiterlijk één kalenderdag vóór de interne aanbieddeadline liggen.", "admin-error")
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            if original:
                candidate_copy = "\n".join(
                    [fields[k] for k in PUBLIC_TEXT if k != "sollicitatie_deadline"] +
                    [v for k in PUBLIC_LISTS for v in fields[k]]
                )
                copy_deadline, copy_conflicting = explicit_deadline({"ai_source": candidate_copy})
                if copy_deadline == original or copy_conflicting:
                    flash("Verwijder de interne aanbieddeadline uit de openbare vacaturetekst. Gebruik alleen het kandidaatdeadlineveld.", "admin-error")
                    return redirect(url_for("workflow.draft", draft_id=draft_id))
            # Fail closed if obvious private content is in any candidate-facing text.
            if any(clean_source(fields[k])[1] for k in PUBLIC_TEXT) or any(
                clean_source(v)[1] for k in PUBLIC_LISTS for v in fields[k]
            ):
                flash(
                    "Een openbaar veld bevat mogelijk interne gegevens of een contactlink; verwijder die eerst.",
                    "admin-error",
                )
                return redirect(url_for("workflow.draft", draft_id=draft_id))
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            values = {
                "aangemaakt_op": now,
                "actief": True,
                "sector": sector_for(fields["functiegebied"]),
                "notities": private.get("notes", ""),
                **{k: fields[k] for k in PUBLIC_TEXT},
                **{
                    k + "_json": json.dumps(fields[k], ensure_ascii=False)
                    for k in PUBLIC_LISTS
                },
                **{k: fields[k] for k in ("tarief_uur", "salaris_max", "uren_min")},
            }
            cols = list(values)
            new = db.execute(
                "INSERT INTO opdrachten ("
                + ",".join(cols)
                + ") VALUES ("
                + ",".join(["%s"] * len(cols))
                + ") RETURNING id",
                list(values.values()),
            ).fetchone()
            db.execute(
                """UPDATE naaf_job_drafts SET public_fields=%s,private_fields=%s,status='approved',
               reviewed_by_admin=%s,reviewed_at=now(),published_opdracht_id=%s WHERE id=%s""",
                (Jsonb(fields), Jsonb(private), admin_email, new["id"], draft_id),
            )
            db.execute(
                "UPDATE naaf_incoming_messages SET ingestion_state='processed' WHERE id=%s",
                (d["message_id"],),
            )
            commit_db(db)
            flash(
                "Gecontroleerde vacature gepubliceerd. Er is geen e-mail verstuurd.",
                "admin-success",
            )
            return redirect(url_for("workflow.draft", draft_id=draft_id))
        attachments = db.execute(
            "SELECT id,original_name,extraction_status,extracted_text FROM naaf_source_attachments WHERE message_id=%s ORDER BY created_at",
            (d["message_id"],),
        ).fetchall()
        reply = (
            d["private_fields"].get("reply_draft")
            or "Hallo,\n\nBedankt voor de ontvangen vacature. We bekijken de opdracht en nemen contact op zodra we een passende professional hebben.\n\nMet vriendelijke groet,\nnaaf"
        )
        fields = public_fields(d["public_fields"])
        candidates = db.execute(
            """SELECT p.id,p.naam,p.vakgebied,p.woonplaats,p.beschikbaarheid,p.voorkeur,p.tags_json,p.ervaring,
            c.* FROM professional_aanmeldingen p JOIN naaf_candidate_preferences c ON p.id=c.professional_id
            WHERE c.hotlist"""
        ).fetchall()
        job = {
            **fields,
            "sector": sector_for(fields.get("functiegebied", "")),
            **{k + "_json": fields.get(k, []) for k in PUBLIC_LISTS},
        }
        preview_matches = (
            top_four(job, candidates)
            if fields.get("functiegebied") in functions
            else []
        )
        return render_template(
            "admin_draft.html",
            draft=d,
            attachments=attachments,
            functions=functions,
            fields=fields,
            reply=reply,
            preview_matches=preview_matches,
            suggested_recipient=parseaddr(d["sender"] or "")[1],
        )

    @bp.route("/admin/inbox/<uuid:draft_id>/reply", methods=["POST"])
    @admin_required
    def reply(draft_id):
        db = get_db()
        d = get_draft(draft_id, True)
        if is_test_subject(d["subject"]):
            flash("Voor testvacatures wordt geen antwoord verstuurd.", "admin-error")
            return redirect(url_for("workflow.draft", draft_id=draft_id))
        private = dict(d["private_fields"])
        recipient = request.form.get("recipient", "").strip()
        subject = request.form.get("reply_subject", "").strip()[:200]
        body = request.form.get("reply_body", "").strip()[:12000]
        if (
            request.form.get("confirm_send") != "yes"
            or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", recipient)
            or not subject
            or not body
            or "\r" in subject
            or "\n" in subject
        ):
            flash(
                "Controleer ontvanger, onderwerp en tekst en bevestig verzending.",
                "admin-error",
            )
            return redirect(url_for("workflow.draft", draft_id=draft_id))
        if private.get("reply_state") in ("sending", "sent"):
            flash(
                "Dit antwoord is al verstuurd of de verzending is nog niet bevestigd.",
                "admin-error",
            )
            return redirect(url_for("workflow.draft", draft_id=draft_id))
        private.update(
            reply_state="sending",
            reply_draft=body,
            reply_recipient=recipient,
            reply_subject=subject,
        )
        db.execute(
            "UPDATE naaf_job_drafts SET private_fields=%s WHERE id=%s",
            (Jsonb(private), draft_id),
        )
        commit_db(db)
        ok = bool(send_email and send_email(subject, body, recipient))
        private.update(reply_state="sent" if ok else "failed")
        db.execute(
            "UPDATE naaf_job_drafts SET private_fields=%s WHERE id=%s",
            (Jsonb(private), draft_id),
        )
        commit_db(db)
        flash(
            "Antwoord verstuurd." if ok else "Verzending niet gelukt; controleer SMTP.",
            "admin-success" if ok else "admin-error",
        )
        return redirect(url_for("workflow.draft", draft_id=draft_id))

    @bp.route("/admin/inbox/bijlage/<uuid:attachment_id>")
    @admin_required
    def attachment(attachment_id):
        a = (
            get_db()
            .execute(
                "SELECT storage_path,original_name FROM naaf_source_attachments WHERE id=%s",
                (attachment_id,),
            )
            .fetchone()
        )
        if not a:
            abort(404)
        return private_download(a["storage_path"], a["original_name"])

    def pref_form(professional_id, is_admin):
        db = get_db()
        p = db.execute(
            "SELECT id,naam,beschikbaarheid FROM professional_aanmeldingen WHERE id=%s",
            (professional_id,),
        ).fetchone()
        if not p:
            abort(404)
        pref = (
            db.execute(
                "SELECT * FROM naaf_candidate_preferences WHERE professional_id=%s",
                (professional_id,),
            ).fetchone()
            or {}
        )
        if request.method == "POST":
            try:
                values = preference_input(request.form)
            except ValueError as e:
                flash(
                    str(e), "admin-error" if is_admin else "professional-profiel-error"
                )
                return (
                    render_template(
                        "preferences.html",
                        person=p,
                        pref=dict(request.form),
                        is_admin=is_admin,
                    ),
                    400,
                )
            if is_admin:
                values["hotlist"] = request.form.get("hotlist") == "yes"
                values["notes"] = request.form.get("notes", "")[:10000]
                if request.form.get("confirm_available") == "yes":
                    if not values["hotlist"]:
                        flash("Zet de kandidaat eerst op de hotlist.", "admin-error")
                        return (
                            render_template(
                                "preferences.html",
                                person=p,
                                pref=pref,
                                is_admin=is_admin,
                            ),
                            400,
                        )
                    values["available_confirmed_at"] = datetime.now(timezone.utc)
                    db.execute(
                        "UPDATE professional_aanmeldingen SET beschikbaarheid=%s WHERE id=%s",
                        (date.today().isoformat(), professional_id),
                    )
                elif not values["hotlist"]:
                    values["available_confirmed_at"] = None
            cols = list(values)
            db.execute(
                "INSERT INTO naaf_candidate_preferences (professional_id,"
                + ",".join(cols)
                + ") VALUES ("
                + ",".join(["%s"] * (len(cols) + 1))
                + ") ON CONFLICT(professional_id) DO UPDATE SET "
                + ",".join(f"{c}=EXCLUDED.{c}" for c in cols)
                + ",updated_at=now()",
                [professional_id, *values.values()],
            )
            commit_db(db)
            flash(
                "Voorkeuren bewaard.",
                "admin-success" if is_admin else "professional-profiel-success",
            )
            return redirect(
                url_for("admin_professional_detail", professional_id=professional_id)
                if is_admin
                else url_for("professional_dashboard")
            )
        return render_template(
            "preferences.html", person=p, pref=pref, is_admin=is_admin
        )

    @bp.route(
        "/admin/professionals/<int:professional_id>/voorkeuren", methods=["GET", "POST"]
    )
    @admin_required
    def admin_preferences(professional_id):
        return pref_form(professional_id, True)

    @bp.route("/professional/voorkeuren", methods=["GET", "POST"])
    @professional_required
    def my_preferences():
        from flask import session

        return pref_form(session["professional_id"], False)

    @bp.route("/admin/hotlist")
    @admin_required
    def hotlist():
        people = (
            get_db()
            .execute(
                """SELECT p.id,p.naam,p.vakgebied,p.woonplaats,p.beschikbaarheid,c.*
             FROM professional_aanmeldingen p JOIN naaf_candidate_preferences c ON p.id=c.professional_id
             WHERE c.hotlist ORDER BY c.available_confirmed_at DESC NULLS LAST"""
            )
            .fetchall()
        )
        return render_template(
            "admin_hotlist.html",
            people=[{**p, "ready": today_available(p)} for p in people],
        )

    @bp.route("/admin/opdrachten/<int:opdracht_id>/matching", methods=["GET", "POST"])
    @admin_required
    def matching(opdracht_id):
        """Bereken de top 4 en beheer gecontroleerde of indicatieve reisafstanden."""
        from travel_routes import configured, distance_for_person, save_estimates

        db = get_db()
        job = db.execute(
            "SELECT * FROM opdrachten WHERE id=%s", (opdracht_id,)
        ).fetchone()
        if not job:
            abort(404)
        people = db.execute(
            """SELECT p.id,p.naam,p.vakgebied,p.woonplaats,p.beschikbaarheid,p.voorkeur,p.tags_json,p.ervaring,c.*,
                      dist.distance_km,dist.distance_source,dist.origin_city,dist.destination_city
                 FROM professional_aanmeldingen p JOIN naaf_candidate_preferences c ON c.professional_id=p.id
                 LEFT JOIN naaf_match_distances dist ON dist.professional_id=p.id AND dist.opdracht_id=%s
                 WHERE c.hotlist""",
            (opdracht_id,),
        ).fetchall()
        people = [{**p, **distance_for_person(p, p, job)} for p in people]
        if request.method == "POST":
            if request.form.get("action") == "estimate":
                try:
                    if request.form.get("privacy_confirm") != "yes":
                        raise ValueError(
                            "Bevestig het gebruik van uitsluitend woonplaatsnamen."
                        )
                    n, failed = save_estimates(
                        db, job, [p for p in people if today_available(p)]
                    )
                    flash(
                        f"{n} indicatieve routes berekend; {failed} niet beschikbaar. Controleer de werkelijke reisafstand.",
                        "admin-success",
                    )
                except ValueError as exc:
                    flash(str(exc), "admin-error")
            else:
                try:
                    person_id = int(request.form.get("professional_id", ""))
                    km = int(request.form.get("distance_km", ""))
                    person = next((p for p in people if p["id"] == person_id), None)
                    if person is None or not 0 <= km <= 1000:
                        raise ValueError
                    db.execute(
                        """INSERT INTO naaf_match_distances(opdracht_id,professional_id,distance_km,distance_source,calculated_at,origin_city,destination_city)
                     VALUES (%s,%s,%s,'manual',now(),%s,%s)
                     ON CONFLICT(opdracht_id,professional_id) DO UPDATE SET distance_km=EXCLUDED.distance_km,distance_source='manual',calculated_at=now(),origin_city=EXCLUDED.origin_city,destination_city=EXCLUDED.destination_city""",
                        (
                            opdracht_id,
                            person_id,
                            km,
                            person.get("woonplaats"),
                            job.get("locatie"),
                        ),
                    )
                    commit_db(db)
                except ValueError:
                    flash("Ongeldige kandidaat of afstand.", "admin-error")
            return redirect(url_for("workflow.matching", opdracht_id=opdracht_id))
        return render_template(
            "admin_matching.html",
            job=job,
            people=people,
            matches=top_four(job, people),
            routes_configured=configured(),
        )

    app.register_blueprint(bp)
