"""Kandidaten- en vacaturedatabase voor beheer (Loxo-achtig overzicht).

Eén zoekbare lijst met alle kandidaten en alle vacatures, met per item een
detailpagina. Alleen voor beheerders; er wordt niets extern verstuurd.
"""

import json
import uuid
from datetime import date

from flask import abort, flash, redirect, render_template, request, url_for

from operations import CHANNELS, STAGES, amsterdam_today


def register_ats(app, *, get_db, admin_required, admin_email, functions, sectoren,
                 safe_professional, private_download, deadline_info):
    from flask import Blueprint

    bp = Blueprint("ats", __name__, url_prefix="/admin")
    sector_namen = [s["naam"] for s in sectoren.values()]
    # "Nieuw" is de standaardwaarde (= geen status); "Voorgesteld" wordt niet meer gebruikt.
    stage_keuze = {k: v for k, v in STAGES.items() if k not in ("nieuw", "voorgesteld")}

    def _json_list(value):
        try:
            data = json.loads(value or "[]")
            return data if isinstance(data, list) else []
        except (TypeError, ValueError):
            return []

    def _initialen(naam):
        delen = [d for d in (naam or "").replace("[", " ").replace("]", " ").split() if d.isalpha()]
        return ((delen[0][0] + (delen[-1][0] if len(delen) > 1 else "")) if delen else "?").upper()

    # ---------------------------------------------------------------- kandidaten
    @bp.get("/kandidaten")
    @admin_required
    def kandidaten():
        q = request.args.get("q", "").strip()[:100]
        sector = request.args.get("sector", "")
        stage = request.args.get("stage", "")
        hotlist = request.args.get("hotlist") == "1"
        like = "%" + q.lower() + "%"
        rows = get_db().execute(
            """SELECT p.id,p.naam,p.email,p.telefoon,p.vakgebied,p.woonplaats,p.beschikbaarheid,
                      p.tags_json,p.cv_bestandsnaam,p.profielfoto_bestandsnaam,p.aangemaakt_op,
                      coalesce(c.stage,'nieuw') AS stage,c.followup_on,
                      coalesce(pr.hotlist,false) AS hotlist,coalesce(pr.desired_functions,'') AS desired_functions,
                      (SELECT count(*) FROM sollicitaties s WHERE s.professional_id=p.id
                         OR lower(s.email)=lower(p.email)) AS aantal_sollicitaties
               FROM professional_aanmeldingen p
               LEFT JOIN naaf_crm_profiles c ON c.professional_id=p.id
               LEFT JOIN naaf_candidate_preferences pr ON pr.professional_id=p.id
               WHERE (%s='' OR lower(concat_ws(' ',p.naam,p.email,p.telefoon,p.woonplaats,p.vakgebied,
                        p.tags_json,p.ervaring,p.toelichting,pr.desired_functions,pr.desired_regions)) LIKE %s)
                 AND (%s='' OR p.vakgebied=%s OR (p.vakgebied='Beide specialisaties' AND %s<>''))
                 AND (%s='' OR coalesce(c.stage,'nieuw')=%s)
                 AND (NOT %s OR coalesce(pr.hotlist,false))
               ORDER BY p.id DESC LIMIT 500""",
            (q, like, sector, sector, sector, stage, stage, hotlist),
        ).fetchall()
        lijst = []
        for r in rows:
            item = dict(r)
            item["tags"] = _json_list(r["tags_json"])[:4]
            item["initialen"] = _initialen(r["naam"])
            lijst.append(item)
        return render_template(
            "admin_kandidaten.html", kandidaten=lijst, q=q, sector=sector, stage=stage,
            hotlist=hotlist, stages=STAGES, stage_keuze=stage_keuze, sector_namen=sector_namen, today=amsterdam_today(),
        )

    @bp.route("/kandidaten/<int:professional_id>", methods=["GET", "POST"])
    @admin_required
    def kandidaat(professional_id):
        db = get_db()
        row = db.execute(
            "SELECT * FROM professional_aanmeldingen WHERE id=%s", (professional_id,)
        ).fetchone()
        if not row:
            abort(404)
        if request.method == "POST":
            action = request.form.get("action")
            terug = url_for("ats.kandidaat", professional_id=professional_id)
            if action == "status":
                stage = request.form.get("stage", "")
                followup = request.form.get("followup_on", "")
                try:
                    followup_date = date.fromisoformat(followup) if followup else None
                    if stage not in STAGES:
                        raise ValueError
                except ValueError:
                    flash("Ongeldige status of opvolgdatum.", "admin-error")
                    return redirect(terug)
                db.execute(
                    """INSERT INTO naaf_crm_profiles(professional_id,stage,followup_on) VALUES (%s,%s,%s)
                       ON CONFLICT(professional_id) DO UPDATE SET stage=EXCLUDED.stage,
                       followup_on=EXCLUDED.followup_on,updated_at=now()""",
                    (professional_id, stage, followup_date),
                )
                flash("Status bijgewerkt.", "admin-success")
            elif action == "notitie":
                channel = request.form.get("channel", "")
                summary = request.form.get("summary", "").strip()
                if channel not in CHANNELS or not 1 <= len(summary) <= 4000:
                    flash("Kies een type en schrijf maximaal 4000 tekens.", "admin-error")
                    return redirect(terug)
                db.execute(
                    "INSERT INTO naaf_crm_contacts(id,professional_id,channel,summary,created_by) VALUES (%s,%s,%s,%s,%s)",
                    (uuid.uuid4(), professional_id, channel, summary, admin_email),
                )
                flash("Toegevoegd aan de tijdlijn.", "admin-success")
            else:
                abort(400)
            db.commit()
            return redirect(terug)

        persoon = {**safe_professional(row), "tags": _json_list(row["tags_json"]),
                   "initialen": _initialen(row["naam"])}
        crm = db.execute(
            "SELECT * FROM naaf_crm_profiles WHERE professional_id=%s", (professional_id,)
        ).fetchone() or {"stage": "nieuw", "followup_on": None}
        voorkeur = db.execute(
            "SELECT * FROM naaf_candidate_preferences WHERE professional_id=%s", (professional_id,)
        ).fetchone()
        tijdlijn = db.execute(
            "SELECT * FROM naaf_crm_contacts WHERE professional_id=%s ORDER BY contacted_at DESC LIMIT 100",
            (professional_id,),
        ).fetchall()
        sollicitaties = db.execute(
            """SELECT s.id,s.status,s.aangemaakt_op,o.id AS opdracht_id,o.titel,o.locatie
               FROM sollicitaties s JOIN opdrachten o ON o.id=s.opdracht_id
               WHERE s.professional_id=%s OR lower(s.email)=lower(%s) ORDER BY s.id DESC""",
            (professional_id, row["email"]),
        ).fetchall()

        # Passende open vacatures: dezelfde regels als de hotlist-matching.
        passend = []
        try:
            from workflow import score_candidate

            person = {**dict(row), **(dict(voorkeur) if voorkeur else {}),
                      "distance_km": None, "distance_source": None}
            for job in db.execute("SELECT * FROM opdrachten WHERE actief ORDER BY id DESC LIMIT 100").fetchall():
                if job["functiegebied"] not in functions:
                    continue
                info = deadline_info(job["sollicitatie_deadline"])
                if info and info["verstreken"]:
                    continue
                m = score_candidate(dict(job), person)
                if m is not None:
                    passend.append({"job": job, "score": m["score"], "reasons": m["reasons"]})
            passend.sort(key=lambda m: -m["score"])
            passend = passend[:5]
        except Exception:  # matching is extra info; nooit de pagina laten falen
            passend = []

        return render_template(
            "admin_kandidaat.html", p=persoon, crm=crm, voorkeur=voorkeur, tijdlijn=tijdlijn,
            sollicitaties=sollicitaties, passend=passend, stages=STAGES, stage_keuze=stage_keuze, channels=CHANNELS,
        )

    @bp.get("/kandidaten/<int:professional_id>/cv-voorbeeld")
    @admin_required
    def kandidaat_cv(professional_id):
        row = get_db().execute(
            "SELECT cv_bestandsnaam,cv_originele_naam FROM professional_aanmeldingen WHERE id=%s",
            (professional_id,),
        ).fetchone()
        if not row or not row["cv_bestandsnaam"]:
            abort(404)
        response = private_download(row["cv_bestandsnaam"], row["cv_originele_naam"], inline=True)
        # Alleen dit eigen cv mag in een frame op een eigen beheerpagina.
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        return response

    # ----------------------------------------------------------------- vacatures
    def _status(job):
        info = deadline_info(job["sollicitatie_deadline"])
        if not job["actief"]:
            return "offline", "Offline", info
        if info and info["verstreken"]:
            return "verlopen", "Deadline verlopen", info
        return "online", "Online", info

    @bp.get("/vacatures")
    @admin_required
    def vacatures():
        q = request.args.get("q", "").strip()[:100]
        status = request.args.get("status", "")
        sector = request.args.get("sector", "")
        like = "%" + q.lower() + "%"
        rows = get_db().execute(
            """SELECT o.id,o.titel,o.functiegebied,o.sector,o.locatie,o.uren,o.contractvorm,o.actief,
                      o.sollicitatie_deadline,o.aangemaakt_op,
                      (SELECT count(*) FROM sollicitaties s WHERE s.opdracht_id=o.id) AS aantal,
                      (SELECT count(*) FROM sollicitaties s WHERE s.opdracht_id=o.id
                         AND s.status='in behandeling') AS open_aantal
               FROM opdrachten o
               WHERE (%s='' OR lower(concat_ws(' ',o.titel,o.functiegebied,o.locatie,o.samenvatting,o.sector)) LIKE %s)
                 AND (%s='' OR o.sector=%s)
               ORDER BY o.actief DESC, o.id DESC LIMIT 500""",
            (q, like, sector, sector),
        ).fetchall()
        lijst, tellers = [], {"online": 0, "verlopen": 0, "offline": 0}
        for r in rows:
            sleutel, label, info = _status(r)
            tellers[sleutel] += 1
            if status and sleutel != status:
                continue
            lijst.append({**dict(r), "status_key": sleutel, "status_label": label, "deadline": info})
        return render_template(
            "admin_vacatures.html", vacatures=lijst, q=q, status=status, sector=sector,
            sector_namen=sector_namen, tellers=tellers,
        )

    @bp.get("/vacatures/<int:opdracht_id>")
    @admin_required
    def vacature(opdracht_id):
        db = get_db()
        job = db.execute("SELECT * FROM opdrachten WHERE id=%s", (opdracht_id,)).fetchone()
        if not job:
            abort(404)
        sleutel, label, info = _status(job)
        sollicitanten = db.execute(
            """SELECT s.id,s.naam,s.email,s.telefoon,s.status,s.aangemaakt_op,s.cv_bestandsnaam,
                      coalesce(s.professional_id,p.id) AS professional_id,p.woonplaats
               FROM sollicitaties s
               LEFT JOIN professional_aanmeldingen p ON p.id=s.professional_id
                 OR (s.professional_id IS NULL AND lower(p.email)=lower(s.email))
               WHERE s.opdracht_id=%s ORDER BY s.id DESC""",
            (opdracht_id,),
        ).fetchall()
        return render_template(
            "admin_vacature.html", job=job, status_key=sleutel, status_label=label, deadline=info,
            sollicitanten=[{**dict(s), "initialen": _initialen(s["naam"])} for s in sollicitanten],
            eisen=_json_list(job["eisen_json"]), wensen=_json_list(job["wensen_json"]),
            werkzaamheden=_json_list(job.get("werkzaamheden_json")),
            certificaten=_json_list(job.get("certificaten_json")),
        )

    app.register_blueprint(bp)
