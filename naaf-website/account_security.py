"""Verificatie, wachtwoordherstel en TOTP voor het beheerpaneel.

Tokens worden alleen als hash opgeslagen. De e-mailontvanger kiest pas na
verificatie een wachtwoord; een derde kan geen wachtwoord voor hem vastleggen.
"""

import base64
import hashlib
import hmac
import re
import secrets
import struct
import time

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_account_link(db, email, site_url, send_email, *, person_id=None):
    """Verstuur alleen naar het bekende adres; geef geen accountbestaan prijs."""
    rows = db.execute(
        "SELECT id,email,email_verified_at FROM professional_aanmeldingen WHERE lower(email)=%s FOR UPDATE",
        (email.lower(),),
    ).fetchall()
    # Ambigue historische dubbele e-mailadressen moeten eerst door beheer worden opgelost.
    if len(rows) != 1 or (person_id is not None and rows[0]["id"] != person_id):
        return False
    person = rows[0]
    kind = "reset" if person["email_verified_at"] else "verify"
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM naaf_account_tokens WHERE expires_at<now()")
    # Extra individuele limiet beschermt tegen massaal resetverzoeken vanaf meerdere IP's.
    count = db.execute(
        "SELECT count(*) AS n FROM naaf_account_tokens WHERE professional_id=%s AND created_at>now()-interval '30 minutes'",
        (person["id"],),
    ).fetchone()["n"]
    if count >= 3:
        return False
    db.execute(
        """INSERT INTO naaf_account_tokens(token_hash,professional_id,email,kind,expires_at)
           VALUES (%s,%s,%s,%s,now()+(%s * interval '1 minute'))""",
        (
            token_hash(token),
            person["id"],
            person["email"].lower(),
            kind,
            30 if kind == "reset" else 1440,
        ),
    )
    db.commit()
    link = f"{site_url.rstrip('/')}/account/bevestigen/{token}"
    subject = (
        "Bevestig je NAAF-account"
        if kind == "verify"
        else "Stel een nieuw NAAF-wachtwoord in"
    )
    try:
        sent = send_email(
            subject,
            f"Gebruik deze persoonlijke link om een wachtwoord te kiezen:\n{link}\n\nNiet aangevraagd? Negeer deze e-mail. Deel de link met niemand.",
            person["email"],
        )
    except Exception:
        sent = False
    if not sent:
        # Geen bezorgde link? Laat een nieuwe poging toe met de gewone rate-limit.
        db.execute(
            "DELETE FROM naaf_account_tokens WHERE token_hash=%s", (token_hash(token),)
        )
        db.commit()
    return sent


def consume_account_link(db, token: str, password: str) -> bool:
    """Een geldige, eenmalige link bevestigt het adres en sluit oude sessies."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token) or not 12 <= len(password) <= 128:
        return False
    # Vergrendel eerst de professional; verschillende tokens kunnen niet tegelijk slagen.
    row = db.execute(
        """SELECT p.id,p.email FROM professional_aanmeldingen p
           JOIN naaf_account_tokens t ON t.professional_id=p.id
           WHERE t.token_hash=%s AND t.expires_at>now() AND lower(p.email)=t.email
           FOR UPDATE OF p""",
        (token_hash(token),),
    ).fetchone()
    if not row:
        return False
    valid = db.execute(
        "DELETE FROM naaf_account_tokens WHERE token_hash=%s AND expires_at>now() RETURNING professional_id",
        (token_hash(token),),
    ).fetchone()
    if not valid:
        return False
    db.execute(
        """UPDATE professional_aanmeldingen SET wachtwoord_hash=%s,
           email_verified_at=coalesce(email_verified_at,now()),auth_version=auth_version+1
           WHERE id=%s""",
        (generate_password_hash(password), row["id"]),
    )
    db.execute("DELETE FROM naaf_account_tokens WHERE professional_id=%s", (row["id"],))
    db.commit()
    return True


def rate_allowed(db, key: str, limit: int = 5) -> bool:
    """Gedeelde database-limiet, onafhankelijk van het aantal serverworkers."""
    row = db.execute(
        """INSERT INTO naaf_login_attempts(key_hash,attempts,expires_at)
           VALUES (%s,1,now()+interval '15 minutes')
           ON CONFLICT(key_hash) DO UPDATE SET
             attempts=CASE WHEN naaf_login_attempts.expires_at<now() THEN 1 ELSE naaf_login_attempts.attempts+1 END,
             expires_at=CASE WHEN naaf_login_attempts.expires_at<now() THEN EXCLUDED.expires_at ELSE naaf_login_attempts.expires_at END
           RETURNING attempts""",
        (token_hash(key),),
    ).fetchone()
    db.commit()
    return row["attempts"] <= limit


def totp_step(secret: str, code: str, now=None):
    """RFC 6238, zes cijfers, maximaal één tijdstap klokafwijking."""
    if not re.fullmatch(r"\d{6}", code or ""):
        return None
    try:
        cleaned = secret.strip().replace(" ", "").upper()
        key = base64.b32decode(cleaned + "=" * ((-len(cleaned)) % 8), casefold=True)
        if len(key) < 20:
            return None
    except (ValueError, TypeError):
        return None
    step = int(time.time() if now is None else now) // 30
    for counter in (step, step - 1, step + 1):
        digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
        offset = digest[-1] & 15
        value = (
            int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
        ) % 1000000
        if hmac.compare_digest(f"{value:06d}", code):
            return counter
    return None


def mfa_stamp(secret: str, app_key) -> str:
    key = app_key.encode() if isinstance(app_key, str) else app_key
    return hmac.new(key, secret.encode(), hashlib.sha256).hexdigest()


def accept_totp(db, email, secret, code, app_key) -> bool:
    """Een gebruikte code is pas bij een volgende 30-secondenstap weer toegestaan."""
    step = totp_step(secret, code)
    if step is None:
        return False
    stamp = mfa_stamp(secret, app_key)
    row = db.execute(
        """INSERT INTO naaf_admin_mfa(email,secret_stamp,last_step) VALUES (%s,%s,%s)
           ON CONFLICT(email) DO UPDATE SET secret_stamp=EXCLUDED.secret_stamp,last_step=EXCLUDED.last_step
           WHERE naaf_admin_mfa.secret_stamp<>EXCLUDED.secret_stamp OR naaf_admin_mfa.last_step<EXCLUDED.last_step
           RETURNING email""",
        (email.lower(), stamp, step),
    ).fetchone()
    return row is not None


def professional_session(db, sess):
    """Controleer eigenaarschap en intrekking ook bij bestaande sessiecookies."""
    if not sess.get("professional_id") or sess.get("auth_version") is None:
        return None
    return db.execute(
        "SELECT id FROM professional_aanmeldingen WHERE id=%s AND email_verified_at IS NOT NULL AND auth_version=%s",
        (sess["professional_id"], sess["auth_version"]),
    ).fetchone()


def register_account_routes(app, *, get_db, site_url, send_email):
    bp = Blueprint("accounts", __name__, url_prefix="/account")

    @bp.route("/link", methods=["GET", "POST"])
    def request_link():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()[:254]
            db = get_db()
            if rate_allowed(
                db, "account-link|" + str(request.remote_addr), 10
            ) and rate_allowed(db, "account-email|" + email, 3):
                if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                    issue_account_link(db, email, site_url, send_email)
            flash(
                "Als dit adres bij ons bekend is, sturen we een persoonlijke link. Controleer ook je spammap.",
                "account-info",
            )
            return redirect(url_for("accounts.request_link"))
        return render_template("account_link.html")

    @bp.route("/bevestigen/<token>", methods=["GET", "POST"])
    def confirm(token):
        if request.method == "POST":
            db = get_db()
            if not rate_allowed(db, "account-confirm|" + str(request.remote_addr), 15):
                return render_template("account_confirm.html", unavailable=True), 429
            password = request.form.get("wachtwoord", "")
            if (
                password != request.form.get("bevestig", "")
                or not 12 <= len(password) <= 128
            ):
                flash(
                    "Kies een wachtwoord van 12–128 tekens en bevestig het correct.",
                    "account-info",
                )
            elif consume_account_link(db, token, password):
                session.clear()
                flash(
                    "Je e-mailadres is bevestigd en je wachtwoord is ingesteld. Je kunt inloggen.",
                    "admin-success",
                )
                return redirect(url_for("admin_login"))
            else:
                return render_template("account_confirm.html", unavailable=True), 400
        return render_template("account_confirm.html", unavailable=False)

    app.register_blueprint(bp)
