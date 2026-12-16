"""N8N machine-to-machine bridge: import draft mail and maintain the existing queue.

No candidate records, database credentials, public vacancy writes or outbound email
are exposed. The browser admin routes keep their normal session + CSRF protection.
"""
import base64
import binascii
import os
import re
import secrets
from email.utils import parseaddr
from functools import wraps

from flask import Blueprint, request, jsonify, current_app
from workflow import parse_eml, import_message
from admin_workflow import generate_draft
from ai_queue import enqueue, run_one
from operations import refresh_notifications, worker_status

MAX_RAW = 14 * 1024 * 1024  # Base64 envelope stays within Flask's 20 MiB limit.
GMAIL_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
CSRF_EXEMPT_ENDPOINTS = frozenset({"n8n.import_mail", "n8n.maintain"})


def token_configured():
    return len(os.environ.get("NAAF_N8N_TOKEN", "")) >= 32


def allowed_senders():
    return {entry.strip().lower() for entry in
            os.environ.get("NAAF_N8N_ALLOWED_SENDERS", "").split(",") if entry.strip()}


def automatic_ai():
    return os.environ.get("NAAF_N8N_AI_AUTOMATIC") == "1"


def decode_gmail_message(data):
    """Validate Google's full RFC 2822 base64url message, not just the text body."""
    if not isinstance(data, dict):
        raise ValueError("invalid_body")
    message_id, raw = data.get("gmail_id"), data.get("raw")
    if not isinstance(message_id, str) or not GMAIL_ID.fullmatch(message_id):
        raise ValueError("invalid_gmail_id")
    if not isinstance(raw, str) or not raw or len(raw) > ((MAX_RAW + 2) // 3) * 4:
        raise ValueError("invalid_message_size")
    try:
        payload = base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("invalid_base64") from None
    if not payload or len(payload) > MAX_RAW:
        raise ValueError("invalid_message_size")
    return message_id, payload


def register_n8n(app, *, get_db, upload_dir, ai_extract, ai_error, functions):
    bp = Blueprint("n8n", __name__, url_prefix="/api/n8n")

    @bp.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    def protected(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            expected = os.environ.get("NAAF_N8N_TOKEN", "")
            if not token_configured():
                return jsonify(ok=False, error="integration_disabled"), 503
            authorization = request.headers.get("Authorization", "")
            supplied = authorization[7:] if authorization.startswith("Bearer ") else ""
            if not supplied or not secrets.compare_digest(supplied.encode(), expected.encode()):
                return jsonify(ok=False, error="unauthorized"), 401
            return view(*args, **kwargs)
        return wrapper

    @bp.get("/status")
    @protected
    def status():
        return jsonify(ok=True, allowed_senders_configured=bool(allowed_senders()),
                       automatic_ai=automatic_ai() and bool(os.environ.get("GROQ_API_KEY")),
                       mode="draft_only")

    @bp.post("/vacaturemail")
    @protected
    def import_mail():
        permitted = allowed_senders()
        if not permitted:
            return jsonify(ok=False, error="senders_not_configured"), 503
        if not request.is_json:
            return jsonify(ok=False, error="json_required"), 415
        try:
            gmail_id, raw = decode_gmail_message(request.get_json(silent=True))
            parsed = parse_eml(raw)
        except (ValueError, TypeError, UnicodeError):
            return jsonify(ok=False, error="invalid_email"), 400
        # Header address is a routing allowlist, NOT authentication of the sender.
        # Only approved Gmail label traffic is forwarded; review still required.
        if parseaddr(parsed.get("sender", ""))[1].lower() not in permitted:
            return jsonify(ok=False, error="sender_not_allowed"), 403
        if not str(parsed.get("body") or "").strip() and not parsed.get("attachments"):
            return jsonify(ok=False, error="empty_email"), 400
        # Keep the existing Message-ID to deduplicate against the Python IMAP worker.
        if not parsed.get("message_id"):
            parsed["message_id"] = "gmail:" + gmail_id
        db = get_db()
        try:
            draft_id, created = import_message(db, parsed, upload_dir)
            if draft_id is None:
                db.rollback()
                return jsonify(ok=False, error="duplicate_without_draft"), 409
            if created and automatic_ai():
                enqueue(db, draft_id)
            db.commit()
        except Exception:
            db.rollback()
            current_app.logger.error("n8n vacature-import mislukt.")
            return jsonify(ok=False, error="import_failed"), 500
        # Status is ancillary; an already committed draft remains idempotent on retry.
        try:
            worker_status(db, "n8n-vacature-inbox", "ok")
        except Exception:
            db.rollback()
            current_app.logger.warning("n8n invoerstatus kon niet worden opgeslagen.")
        return jsonify(ok=True, gmail_id=gmail_id, draft_id=str(draft_id),
                       created=bool(created)), 201 if created else 200

    @bp.post("/werkvoorraad")
    @protected
    def maintain():
        db = get_db()
        try:
            # At most one leased queue job per call, no independent publication.
            processed = False
            if automatic_ai() and os.environ.get("GROQ_API_KEY"):
                processed = run_one(db, generate_draft, ai_extract, ai_error)
            refresh_notifications(db, functions=functions)
            worker_status(db, "n8n-werkvoorraad", "ok")
            return jsonify(ok=True, queue_job_processed=bool(processed))
        except Exception:
            db.rollback()
            current_app.logger.error("n8n werkvoorraad tijdelijk niet bereikbaar.")
            try:
                worker_status(db, "n8n-werkvoorraad", "error")
            except Exception:
                db.rollback()
            return jsonify(ok=False, error="maintenance_failed"), 500

    app.register_blueprint(bp)
