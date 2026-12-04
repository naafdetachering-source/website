"""Lees een aparte IMAP-map. Deze worker verwijdert, verplaatst en verzendt geen mails."""

import imaplib
import os
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from workflow import MAX_MESSAGE, parse_eml, import_message
from admin_workflow import generate_draft
from ai_queue import enqueue, run_one


def poll_once():
    """Haal nieuwe vacaturemails op en zet toegestane concepten in de AI-wachtrij."""
    from app import app, get_db, UPLOAD_FOLDER, ai_extract_opdracht, AIExtractError

    host = os.environ.get("IMAP_HOST")
    user = os.environ.get("IMAP_USER")
    password = os.environ.get("IMAP_PASSWORD")
    allowed = {
        v.strip().lower()
        for v in os.environ.get("IMAP_ALLOWED_SENDERS", "").split(",")
        if v.strip()
    }
    if not all((host, user, password, allowed)):
        raise RuntimeError(
            "IMAP_HOST, IMAP_USER, IMAP_PASSWORD en IMAP_ALLOWED_SENDERS zijn verplicht."
        )
    folder = os.environ.get("IMAP_FOLDER", "INBOX")
    with imaplib.IMAP4_SSL(
        host,
        int(os.environ.get("IMAP_PORT", "993")),
        ssl_context=ssl.create_default_context(),
        timeout=20,
    ) as mailbox:
        mailbox.login(user, password)
        status, _ = mailbox.select(folder, readonly=True)
        if status != "OK":
            raise RuntimeError("IMAP-map niet beschikbaar.")
        since = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%d-%b-%Y")
        status, data = mailbox.uid("SEARCH", None, "SINCE", since)
        if status != "OK":
            raise RuntimeError("IMAP-zoekopdracht mislukt.")
        # Dedicated inbox: scan oldest first; the database makes repeated polling idempotent.
        count = 0
        for uid in data[0].split()[-1000:]:
            try:
                status, meta = mailbox.uid(
                    "FETCH", uid, "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM)])"
                )
                if status != "OK":
                    continue
                from email import message_from_bytes

                record = next((x for x in meta if isinstance(x, tuple)), None)
                if not record:
                    continue
                import re

                size = re.search(rb"RFC822.SIZE (\d+)", record[0])
                if size and int(size.group(1)) > MAX_MESSAGE:
                    continue
                header = message_from_bytes(record[1])
                if parseaddr(header.get("From", ""))[1].lower() not in allowed:
                    continue
                status, parts = mailbox.uid("FETCH", uid, "(BODY.PEEK[])")
                if status != "OK":
                    continue
                record = next((part for part in parts if isinstance(part, tuple)), None)
                if not record:
                    continue
                with app.app_context():
                    db = get_db()
                    parsed = parse_eml(record[1])
                    draft, created = import_message(db, parsed, UPLOAD_FOLDER)
                    if created and os.environ.get("IMAP_AI_AUTOMATIC") == "1":
                        enqueue(db, draft)
                    db.commit()
                    if created:
                        count += 1
            except Exception:
                # Do not log email bodies, credentials or sensitive contents.
                app.logger.error("Een inboxbericht kon niet worden verwerkt.")
        return count


def process_queue():
    """Laat Groq hoogstens één wachtrijtaak per ronde verwerken."""
    from app import app, get_db, ai_extract_opdracht, AIExtractError

    with app.app_context():
        if os.environ.get("IMAP_AI_AUTOMATIC") == "1":
            return run_one(
                get_db(), generate_draft, ai_extract_opdracht, AIExtractError
            )
    return False


def update_status(name, status):
    """Bewaar alleen status en tijd, nooit mailinhoud of inloggegevens."""
    from app import app, get_db
    from operations import worker_status

    with app.app_context():
        worker_status(get_db(), name, status)


def run_cycle():
    """Elke ronde is onafhankelijk: inbox, AI en interne werkvoorraad."""
    from app import app, get_db, FUNCTIES
    from operations import refresh_notifications

    imap_ready = all(
        os.environ.get(key)
        for key in ("IMAP_HOST", "IMAP_USER", "IMAP_PASSWORD", "IMAP_ALLOWED_SENDERS")
    )
    try:
        if imap_ready:
            count = poll_once()
            update_status("Vacature-inbox", "ok")
            print("Nieuwe concepten:", count, flush=True)
        else:
            update_status("Vacature-inbox", "disabled")
    except Exception as exc:
        print("Inboxverwerking mislukt:", type(exc).__name__, flush=True)
        update_status("Vacature-inbox", "error")
    try:
        if os.environ.get("IMAP_AI_AUTOMATIC") == "1" and os.environ.get(
            "GROQ_API_KEY"
        ):
            process_queue()
            # Status betreft bereikbaarheid van de wachtrij, niet een succesvolle externe AI-aanroep.
            update_status("AI-wachtrij", "ok")
        else:
            update_status("AI-wachtrij", "disabled")
    except Exception as exc:
        print("AI-wachtrij tijdelijk niet bereikbaar:", type(exc).__name__, flush=True)
        update_status("AI-wachtrij", "error")
    with app.app_context():
        refresh_notifications(get_db(), functions=FUNCTIES)
    update_status("Werkvoorraad", "ok")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    while True:
        try:
            run_cycle()
        except Exception as exc:
            print("Worker tijdelijk niet bereikbaar:", type(exc).__name__, flush=True)
            if not args.watch:
                raise
        if not args.watch:
            break
        time.sleep(120)
