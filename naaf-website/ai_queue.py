"""Duurzame AI-wachtrij. De worker publiceert of verstuurt nooit zelfstandig."""

from datetime import datetime, timezone, timedelta
from uuid import uuid4

MAX_ATTEMPTS = 8


def retry_delay(attempt: int, retry_after=0) -> int:
    """Bepaal de wachttijd in seconden, inclusief een eventuele API Retry-After."""
    try:
        after = max(0, min(86400, int(float(retry_after))))
    except (TypeError, ValueError, OverflowError):
        after = 0
    return max(120, min(3600, 120 * 2 ** min(6, max(0, attempt - 1))), after)


def enqueue(db, draft_id):
    """Voeg het concept hoogstens één keer toe aan de wachtrij."""
    db.execute(
        """INSERT INTO naaf_ai_jobs(draft_id) VALUES (%s)
        ON CONFLICT(draft_id) DO NOTHING""",
        (draft_id,),
    )


def claim(db):
    """Claim één taak; een databasevergrendeling voorkomt dubbel werk."""
    token = uuid4()
    row = db.execute(
        """WITH due AS (
        SELECT draft_id FROM naaf_ai_jobs
        WHERE attempts < %s AND ((status='queued' AND available_at<=now())
              OR (status='running' AND lease_until<now()))
        ORDER BY available_at FOR UPDATE SKIP LOCKED LIMIT 1)
      UPDATE naaf_ai_jobs j SET status='running',attempts=j.attempts+1,
        claim_token=%s,lease_until=now()+interval '10 minutes',updated_at=now()
      FROM due WHERE j.draft_id=due.draft_id RETURNING j.*""",
        (MAX_ATTEMPTS, token),
    ).fetchone()
    db.execute(
        """UPDATE naaf_ai_jobs SET status='failed',last_error='max_attempts',
      claim_token=NULL,lease_until=NULL,updated_at=now()
      WHERE attempts>=%s AND status='running' AND lease_until<now()""",
        (MAX_ATTEMPTS,),
    )
    db.commit()
    return row


def finish(db, job, status, error=None, delay=0):
    """Werk alleen de taak bij die nog bij deze specifieke workerclaim hoort."""
    db.execute(
        """UPDATE naaf_ai_jobs SET status=%s,last_error=%s,
        available_at=now()+(%s * interval '1 second'),claim_token=NULL,lease_until=NULL,updated_at=now()
        WHERE draft_id=%s AND claim_token=%s""",
        (status, error, delay, job["draft_id"], job["claim_token"]),
    )
    db.commit()


def run_one(db, generate, ai_extract, ai_error):
    """Verwerk één concept; bij een tijdelijke storing volgt een nieuwe poging."""
    job = claim(db)
    if not job:
        return False
    try:
        # Keep the draft and queue transition in a single transaction on success.
        # The worker may never re-generate a manually edited / reviewed concept.
        result = generate(db, job["draft_id"], ai_extract, ai_error, automatic=True)
        finish(db, job, "done" if result else "cancelled")
    except ai_error as exc:
        db.rollback()
        retryable = getattr(exc, "retryable", False) and job["attempts"] < MAX_ATTEMPTS
        finish(
            db,
            job,
            "queued" if retryable else "failed",
            (
                "rate_limit_or_temporary"
                if getattr(exc, "retryable", False)
                else "configuration_or_invalid_source"
            ),
            (
                retry_delay(job["attempts"], getattr(exc, "retry_after", 0))
                if retryable
                else 0
            ),
        )
    except Exception:
        db.rollback()
        # Never put email, CV or error request details into logs/queue metadata.
        finish(
            db,
            job,
            "queued" if job["attempts"] < MAX_ATTEMPTS else "failed",
            "internal_error",
            retry_delay(job["attempts"]),
        )
    return True
