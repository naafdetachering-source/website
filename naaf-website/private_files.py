"""Private binary uploads in the same PostgreSQL transaction as the form."""

import os


def enabled():
    return os.environ.get("NAAF_DB_FILES") == "1"


def initialize(db):
    db.execute("CREATE SCHEMA IF NOT EXISTS naaf_private")
    db.execute("REVOKE ALL ON SCHEMA naaf_private FROM PUBLIC")
    db.execute("""CREATE TABLE IF NOT EXISTS naaf_private.uploads (
        name text PRIMARY KEY, payload bytea NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    )""")
    db.execute("ALTER TABLE naaf_private.uploads ENABLE ROW LEVEL SECURITY")
    db.execute("REVOKE ALL ON naaf_private.uploads FROM PUBLIC")
    db.execute("""DO $$ DECLARE r text; BEGIN
        FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated')
        LOOP
            EXECUTE format('REVOKE ALL ON SCHEMA naaf_private FROM %I',r);
            EXECUTE format('REVOKE ALL ON naaf_private.uploads FROM %I',r);
        END LOOP;
    END $$""")


def put(db, name, payload):
    db.execute(
        "INSERT INTO naaf_private.uploads(name,payload) VALUES (%s,%s)",
        (name, payload),
    )


def read(db, name):
    row = db.execute(
        "SELECT payload FROM naaf_private.uploads WHERE name=%s", (name,)
    ).fetchone()
    return bytes(row["payload"]) if row else None


def delete(db, name):
    db.execute("DELETE FROM naaf_private.uploads WHERE name=%s", (name,))
