"""Encrypted database + private-file backup. Run only on an authorized host.
Requires a compatible pg_dump, age, DATABASE_URL and BACKUP_AGE_RECIPIENT.
Pause web/worker writes for a consistent offline snapshot; never store the age secret key here.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict


def create_backup(destination):
    """Maak een versleutelde kopie van het publieke schema en private bestanden."""
    load_dotenv()
    source = Path(os.environ["UPLOAD_FOLDER"]).resolve()
    target = Path(destination).resolve()
    if not source.is_dir() or target == source or source in target.parents:
        raise ValueError(
            "Kies een bestaande private uploadmap en een aparte back-upbestemming."
        )
    recipient = os.environ["BACKUP_AGE_RECIPIENT"]
    if not recipient.startswith("age1"):
        raise ValueError("Gebruik een publieke age1-recipient.")
    for binary in ("pg_dump", "age"):
        if not shutil.which(binary):
            raise RuntimeError(f"{binary} ontbreekt.")
    settings = conninfo_to_dict(os.environ["DATABASE_URL"])
    env = {**os.environ, "PGSSLMODE": os.environ.get("DB_SSLMODE", "require")}
    # libpq secrets remain in process environment, not the command-line arguments.
    for key, var in (
        ("user", "PGUSER"),
        ("password", "PGPASSWORD"),
        ("host", "PGHOST"),
        ("port", "PGPORT"),
        ("dbname", "PGDATABASE"),
    ):
        if key in settings:
            env[var] = settings[key]
    env.pop("DATABASE_URL", None)
    os.umask(0o077)
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = (
        "naaf-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".tar.gz.age"
    )
    final = target / name
    partial = target / (name + ".partial")
    with tempfile.TemporaryDirectory(prefix="naaf-backup-") as tmp:
        temp = Path(tmp)
        dump = temp / "public.dump"
        subprocess.run(
            ["pg_dump", "--format=custom", "--schema=public", "--file", str(dump)],
            env=env,
            check=True,
        )
        files = sorted(
            p for p in source.iterdir() if p.is_file() and not p.is_symlink()
        )

        def digest(p):
            with p.open("rb") as f:
                return hashlib.file_digest(f, "sha256").hexdigest()

        manifest = {
            "schema": "public",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database_sha256": digest(dump),
            "files": {p.name: digest(p) for p in files},
        }
        (temp / "manifest.json").write_text(json.dumps(manifest, indent=2))
        archive = temp / "backup.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(dump, arcname="public.dump")
            tar.add(temp / "manifest.json", arcname="manifest.json")
            for p in files:
                tar.add(p, arcname="private/" + p.name, recursive=False)
        try:
            subprocess.run(
                ["age", "-r", recipient, "-o", str(partial), str(archive)], check=True
            )
            partial.chmod(0o600)
            if final.exists():
                raise FileExistsError("Back-upnaam bestaat al.")
            partial.rename(final)
        finally:
            partial.unlink(missing_ok=True)
    return final


def record_backup_status(status):
    """Zet de tijd van de laatste lokale versleutelde back-up in Systeem."""
    import psycopg

    try:
        with psycopg.connect(
            os.environ["DATABASE_URL"],
            sslmode=os.environ.get("DB_SSLMODE", "require"),
            connect_timeout=10,
        ) as db:
            db.execute(
                """INSERT INTO naaf_worker_status(worker,status,last_success_at)
                VALUES ('Versleutelde lokale back-up',%s,CASE WHEN %s='ok' THEN now() END)
                ON CONFLICT(worker) DO UPDATE SET checked_at=now(),status=EXCLUDED.status,
                last_success_at=coalesce(EXCLUDED.last_success_at,naaf_worker_status.last_success_at)""",
                (status, status),
            )
    except Exception as exc:
        print("Back-upstatus kon niet worden bewaard:", type(exc).__name__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        result = create_backup(args.output)
    except Exception as exc:
        record_backup_status("error")
        raise SystemExit("Back-up mislukt: " + type(exc).__name__) from None
    record_backup_status("ok")
    print(result)
