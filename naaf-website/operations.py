"""Privé CRM, werkvoorraad en operationele status voor NAAF.

Alle routes vereisen adminrechten. Meldingen zijn interne werkacties: er wordt
geen kandidaat voorgesteld of extern bericht verstuurd zonder jouw keuze.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import os
import uuid

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from workflow import top_four, today_available
from travel_routes import distance_for_person

STAGES = {
    "nieuw": "Nieuw",
    "contact": "Contact gezocht",
    "intake": "Intake",
    "beschikbaar": "Beschikbaar",
    "voorgesteld": "Voorgesteld",
    "gesprek": "Gesprek",
    "geplaatst": "Geplaatst",
    "niet_beschikbaar": "Niet beschikbaar",
}
CHANNELS = {
    "telefoon": "Telefoon",
    "email": "E-mail",
    "gesprek": "Gesprek",
    "notitie": "Notitie",
}


def amsterdam_today():
    return datetime.now(ZoneInfo("Europe/Amsterdam")).date()


def notify(db, key, kind, title, detail="", job_id=None, person_id=None, draft_id=None):
    """Deduplicatie via event_key; gelezen meldingen komen niet steeds terug."""
    db.execute(
        """INSERT INTO naaf_notifications(id,event_key,kind,title,detail,opdracht_id,professional_id,draft_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(event_key) DO NOTHING""",
        (uuid.uuid4(), key, kind, title, detail, job_id, person_id, draft_id),
    )


def worker_status(db, worker, status):
    db.execute(
        """INSERT INTO naaf_worker_status(worker,status,last_success_at)
           VALUES (%s,%s,CASE WHEN %s='ok' THEN now() END)
           ON CONFLICT(worker) DO UPDATE SET checked_at=now(),status=EXCLUDED.status,
           last_success_at=coalesce(EXCLUDED.last_success_at,naaf_worker_status.last_success_at)""",
        (worker, status, status),
    )
    db.commit()


def refresh_notifications(db, today=None, functions=None):
    """Maak meldingen voor komende deadlines, op te volgen kandidaten en mogelijke matches."""
    today = today or amsterdam_today()
    # Alleen nog actieve vacatures, ook als deadline onjuist of niet ingevuld is.
    jobs = db.execute(
        "SELECT * FROM opdrachten WHERE actief ORDER BY id DESC LIMIT 200"
    ).fetchall()
    people = db.execute(
        """SELECT p.id,p.naam,p.vakgebied,p.woonplaats,p.beschikbaarheid,p.voorkeur,p.tags_json,p.ervaring,c.*
                         FROM professional_aanmeldingen p JOIN naaf_candidate_preferences c ON c.professional_id=p.id
                         WHERE c.hotlist"""
    ).fetchall()
    all_distances = {}
    if jobs and people:
        for record in db.execute(
            "SELECT opdracht_id,professional_id,distance_km,distance_source,origin_city,destination_city,calculated_at FROM naaf_match_distances WHERE opdracht_id=ANY(%s)",
            ([job["id"] for job in jobs],),
        ).fetchall():
            all_distances.setdefault(record["opdracht_id"], {})[
                record["professional_id"]
            ] = record
    for job in jobs:
        if functions is not None and job["functiegebied"] not in functions:
            continue
        try:
            deadline = date.fromisoformat(job["sollicitatie_deadline"] or "")
        except ValueError:
            deadline = None
        if deadline:
            days = (deadline - today).days
            # Eén melding bij elke urgentiegrens; geen dagelijkse identieke spam.
            if days <= 7:
                bucket = (
                    "verstreken"
                    if days < 0
                    else (
                        "vandaag"
                        if days == 0
                        else "binnen3" if days <= 3 else "binnen7"
                    )
                )
                label = (
                    "Deadline verstreken"
                    if days < 0
                    else "Deadline vandaag" if days == 0 else "Deadline nadert"
                )
                notify(
                    db,
                    f"deadline:{job['id']}:{deadline}:{bucket}",
                    "deadline",
                    label,
                    job["titel"],
                    job_id=job["id"],
                )
            if days < 0:
                continue
        distances = all_distances.get(job["id"], {})
        eligible = [
            {**p, **distance_for_person(distances.get(p["id"]), p, job)} for p in people
        ]
        for match in top_four(job, eligible, today):
            if match["score"] >= 70 and match["coverage"] >= 60:
                p = match["person"]
                notify(
                    db,
                    f"match:{job['id']}:{p['id']}",
                    "match",
                    "Mogelijke hotlistmatch",
                    f"{p['naam']} · {job['titel']} · score {match['score']}/100. Controleer reisafstand en eisen.",
                    job["id"],
                    p["id"],
                )
    for row in db.execute(
        """SELECT p.id,p.naam,c.followup_on FROM naaf_crm_profiles c
                JOIN professional_aanmeldingen p ON p.id=c.professional_id
                WHERE c.followup_on<=%s AND c.stage NOT IN ('geplaatst','niet_beschikbaar')""",
        (today,),
    ).fetchall():
        notify(
            db,
            f"followup:{row['id']}:{row['followup_on']}",
            "followup",
            "Kandidaat opvolgen",
            row["naam"],
            person_id=row["id"],
        )
    # Ook een nog niet gepubliceerde aanvraag kan een harde biedingsdeadline hebben.
    for draft in db.execute(
        "SELECT id,public_fields FROM naaf_job_drafts WHERE status IN ('concept','review') ORDER BY created_at DESC LIMIT 200"
    ).fetchall():
        fields = draft["public_fields"]
        try:
            deadline = date.fromisoformat(fields.get("sollicitatie_deadline") or "")
        except (ValueError, TypeError):
            continue
        days = (deadline - today).days
        if days <= 7:
            bucket = (
                "verstreken"
                if days < 0
                else "vandaag" if days == 0 else "binnen3" if days <= 3 else "binnen7"
            )
            notify(
                db,
                f"draft-deadline:{draft['id']}:{deadline}:{bucket}",
                "deadline",
                "Conceptdeadline verstreken" if days < 0 else "Conceptdeadline nadert",
                fields.get("titel") or "Nog te beoordelen vacature",
                draft_id=draft["id"],
            )
        # Import- en extractiefouten blijven zichtbaar en herhaalbaar zonder mailspam.
    for row in db.execute(
        "SELECT draft_id FROM naaf_ai_jobs WHERE status='failed' LIMIT 100"
    ).fetchall():
        notify(
            db,
            f"ai-failed:{row['draft_id']}",
            "inbox",
            "AI-concept handmatig controleren",
            "Een concept kon niet automatisch worden verwerkt.",
            draft_id=row["draft_id"],
        )
    db.commit()


def register_operations(app, *, get_db, admin_required, admin_email, functions):
    bp = Blueprint("ops", __name__, url_prefix="/admin")

    @bp.route("/crm")
    @admin_required
    def crm():
        q = request.args.get("q", "").strip()[:100]
        stage = request.args.get("stage", "")
        people = (
            get_db()
            .execute(
                """SELECT p.id,p.naam,p.vakgebied,p.woonplaats,p.email_verified_at,
                 coalesce(c.stage,'nieuw') AS stage,c.followup_on,c.updated_at,
                 (SELECT max(contacted_at) FROM naaf_crm_contacts WHERE professional_id=p.id) AS last_contact
                 FROM professional_aanmeldingen p LEFT JOIN naaf_crm_profiles c ON c.professional_id=p.id
                 WHERE (%s='' OR lower(p.naam) LIKE %s OR lower(p.vakgebied) LIKE %s)
                 AND (%s='' OR coalesce(c.stage,'nieuw')=%s)
                 ORDER BY c.followup_on ASC NULLS LAST,p.id DESC LIMIT 250""",
                (q, "%" + q.lower() + "%", "%" + q.lower() + "%", stage, stage),
            )
            .fetchall()
        )
        return render_template(
            "admin_crm.html",
            people=people,
            stages=STAGES,
            q=q,
            stage=stage,
            today=amsterdam_today(),
        )

    @bp.route("/crm/<int:professional_id>", methods=["GET", "POST"])
    @admin_required
    def crm_detail(professional_id):
        db = get_db()
        person = db.execute(
            "SELECT id,naam,vakgebied,woonplaats,email_verified_at FROM professional_aanmeldingen WHERE id=%s",
            (professional_id,),
        ).fetchone()
        if not person:
            abort(404)
        if request.method == "POST":
            action = request.form.get("action")
            if action == "profile":
                stage = request.form.get("stage", "")
                followup = request.form.get("followup_on", "")
                try:
                    followup_date = date.fromisoformat(followup) if followup else None
                    if stage not in STAGES:
                        raise ValueError
                except ValueError:
                    flash("Ongeldige status of opvolgdatum.", "admin-error")
                    return redirect(
                        url_for("ops.crm_detail", professional_id=professional_id)
                    )
                db.execute(
                    """INSERT INTO naaf_crm_profiles(professional_id,stage,followup_on) VALUES (%s,%s,%s)
                              ON CONFLICT(professional_id) DO UPDATE SET stage=EXCLUDED.stage,followup_on=EXCLUDED.followup_on,updated_at=now()""",
                    (professional_id, stage, followup_date),
                )
            elif action == "contact":
                channel = request.form.get("channel", "")
                summary = request.form.get("summary", "").strip()
                if channel not in CHANNELS or not 1 <= len(summary) <= 4000:
                    flash(
                        "Kies een contacttype en vul maximaal 4000 tekens in.",
                        "admin-error",
                    )
                    return redirect(
                        url_for("ops.crm_detail", professional_id=professional_id)
                    )
                db.execute(
                    "INSERT INTO naaf_crm_contacts(id,professional_id,channel,summary,created_by) VALUES (%s,%s,%s,%s,%s)",
                    (uuid.uuid4(), professional_id, channel, summary, admin_email),
                )
            else:
                abort(400)
            db.commit()
            flash("CRM bijgewerkt.", "admin-success")
            return redirect(url_for("ops.crm_detail", professional_id=professional_id))
        profile = db.execute(
            "SELECT * FROM naaf_crm_profiles WHERE professional_id=%s",
            (professional_id,),
        ).fetchone() or {"stage": "nieuw", "followup_on": None}
        contacts = db.execute(
            "SELECT * FROM naaf_crm_contacts WHERE professional_id=%s ORDER BY contacted_at DESC LIMIT 100",
            (professional_id,),
        ).fetchall()
        return render_template(
            "admin_crm_detail.html",
            person=person,
            profile=profile,
            contacts=contacts,
            stages=STAGES,
            channels=CHANNELS,
        )

    @bp.get("/vergelijk")
    @admin_required
    def compare_profiles():
        from profile_review import compare

        db = get_db()
        jobs = db.execute(
            """SELECT id,titel,locatie,functiegebied,sector,contractvorm,uren_min,eisen_json
               FROM opdrachten WHERE actief ORDER BY id DESC"""
        ).fetchall()
        key = request.args.get("job", type=int)
        job = next((j for j in jobs if j["id"] == key), None) if key is not None else (jobs[0] if jobs else None)
        if key is not None and not job:
            abort(404)
        groups = []
        if job:
            applications = db.execute(
                """SELECT id,naam,functies_json,eis_antwoorden_json FROM sollicitaties
                   WHERE opdracht_id=%s ORDER BY id DESC""", (job["id"],)
            ).fetchall()
            profiles = db.execute(
                """SELECT p.id,p.naam,p.vakgebied,p.tags_json,p.voorkeur,c.desired_functions,c.hours_max
                   FROM professional_aanmeldingen p LEFT JOIN naaf_candidate_preferences c
                   ON c.professional_id=p.id ORDER BY p.id DESC"""
            ).fetchall()
            for title, rows, direct in (("Sollicitaties op deze opdracht", applications, True),
                                        ("Alle inschrijvingen", profiles, False)):
                groups.append((title, [(r, compare(job, r, direct)) for r in rows], direct))
        return render_template("admin_compare_profiles.html", jobs=jobs, job=job, groups=groups)

    def _siblings_sql(row):
        """Zelfde soort melding over hetzelfde concept/opdracht/kandidaat telt als één."""
        if not (row["draft_id"] or row["opdracht_id"] or row["professional_id"]):
            return "id=%s", (row["id"],)
        return (
            "kind=%s AND draft_id IS NOT DISTINCT FROM %s AND opdracht_id IS NOT DISTINCT FROM %s "
            "AND professional_id IS NOT DISTINCT FROM %s",
            (row["kind"], row["draft_id"], row["opdracht_id"], row["professional_id"]),
        )

    def _mark_read(db, identifier):
        row = db.execute(
            "SELECT id,kind,draft_id,opdracht_id,professional_id FROM naaf_notifications WHERE id=%s",
            (identifier,),
        ).fetchone()
        if not row:
            return None
        where, params = _siblings_sql(row)
        db.execute(
            f"UPDATE naaf_notifications SET read_at=now() WHERE read_at IS NULL AND {where}",
            params,
        )
        db.commit()
        return row

    def _target_url(row):
        if row["draft_id"]:
            return url_for("workflow.draft", draft_id=row["draft_id"])
        if row["kind"] == "followup" and row["professional_id"]:
            return url_for("ops.crm_detail", professional_id=row["professional_id"])
        if row["opdracht_id"]:
            return url_for("workflow.matching", opdracht_id=row["opdracht_id"])
        if row["professional_id"]:
            return url_for("ops.crm_detail", professional_id=row["professional_id"])
        if row["kind"] == "inbox":
            return url_for("workflow.inbox")
        if row["kind"] == "worker":
            return url_for("ops.system")
        return url_for("ops.notifications")

    def _ago(moment):
        if not moment:
            return ""
        seconds = (datetime.now(moment.tzinfo) - moment).total_seconds()
        if seconds < 3600:
            return f"{max(1, int(seconds // 60))} min geleden"
        if seconds < 86400:
            return f"{int(seconds // 3600)} uur geleden"
        days = int(seconds // 86400)
        return "gisteren" if days == 1 else f"{days} dagen geleden"

    NOTIFICATION_GROUPS = (
        ("deadline", "Deadlines opdrachten"),
        ("inbox", "Concepten en inbox"),
        ("match", "Mogelijke matches"),
        ("followup", "Kandidaten opvolgen"),
        ("worker", "Systeem"),
    )

    @bp.route("/meldingen", methods=["GET", "POST"])
    @admin_required
    def notifications():
        db = get_db()
        if request.method == "POST":
            action = request.form.get("action", "read")
            if action == "refresh":
                refresh_notifications(db, functions=functions)
            elif action == "read_all":
                kind = request.form.get("kind") or None
                db.execute(
                    "UPDATE naaf_notifications SET read_at=now() WHERE read_at IS NULL"
                    + (" AND kind=%s" if kind else ""),
                    (kind,) if kind else (),
                )
                db.commit()
            else:
                try:
                    identifier = uuid.UUID(request.form.get("id", ""))
                except ValueError:
                    abort(400)
                _mark_read(db, identifier)
            return redirect(url_for("ops.notifications"))
        refresh_notifications(db, functions=functions)
        unread = db.execute(
            "SELECT * FROM naaf_notifications WHERE read_at IS NULL ORDER BY created_at DESC LIMIT 300"
        ).fetchall()
        recent_read = db.execute(
            "SELECT * FROM naaf_notifications WHERE read_at IS NOT NULL ORDER BY read_at DESC LIMIT 20"
        ).fetchall()
        seen, groups = set(), {kind: [] for kind, _ in NOTIFICATION_GROUPS}
        for n in unread:
            key = (n["kind"], n["draft_id"], n["opdracht_id"], n["professional_id"])
            if any(key[1:]):
                if key in seen:
                    continue
                seen.add(key)
            groups.setdefault(n["kind"], []).append({**n, "ago": _ago(n["created_at"])})
        sections = [
            (kind, label, groups[kind]) for kind, label in NOTIFICATION_GROUPS if groups.get(kind)
        ]
        return render_template(
            "admin_notifications.html",
            sections=sections,
            unread_total=sum(len(items) for _, _, items in sections),
            recent_read=[{**n, "ago": _ago(n["read_at"])} for n in recent_read],
        )

    @bp.get("/meldingen/<uuid:notification_id>/open")
    @admin_required
    def open_notification(notification_id):
        """Eén klik: melding afvinken en meteen naar het juiste scherm."""
        db = get_db()
        row = _mark_read(db, notification_id)
        if not row:
            return redirect(url_for("ops.notifications"))
        return redirect(_target_url(row))

    @bp.route("/systeem")
    @admin_required
    def system():
        db = get_db()
        statuses = {
            r["worker"]: r
            for r in db.execute("SELECT * FROM naaf_worker_status").fetchall()
        }
        counts = db.execute(
            "SELECT status,count(*) AS n FROM naaf_ai_jobs GROUP BY status"
        ).fetchall()
        config = {
            "IMAP": all(
                os.environ.get(k)
                for k in (
                    "IMAP_HOST",
                    "IMAP_USER",
                    "IMAP_PASSWORD",
                    "IMAP_ALLOWED_SENDERS",
                )
            ),
            "n8n-koppeling": len(os.environ.get("NAAF_N8N_TOKEN", "")) >= 32
            and bool(os.environ.get("NAAF_N8N_ALLOWED_SENDERS", "").strip()),
            "n8n AI automatisch": os.environ.get("NAAF_N8N_AI_AUTOMATIC") == "1",
            "SMTP": all(
                os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")
            ),
            "Groq": bool(os.environ.get("GROQ_API_KEY")),
            "AI automatisch": os.environ.get("IMAP_AI_AUTOMATIC") == "1",
            "Beheerder 2FA": bool(os.environ.get("ADMIN_TOTP_SECRET")),
            "Versleutelde back-up": bool(os.environ.get("BACKUP_AGE_RECIPIENT")),
            "Routeberekening": bool(
                os.environ.get("ROUTE_OSRM_URL")
                and os.environ.get("ROUTE_GEOCODER_URL")
            ),
        }
        return render_template(
            "admin_system.html", statuses=statuses, counts=counts, config=config
        )

    app.register_blueprint(bp)
