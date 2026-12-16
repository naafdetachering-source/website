"""Isolated API tests: synthetic messages only, no real mail, AI or database."""
import base64
from email.message import EmailMessage
from unittest.mock import Mock
from uuid import uuid4

import pytest
from flask import Flask

import n8n_bridge as bridge

TOKEN = "fixture-only-" + "x" * 40


def envelope(sender="vacatures@example.com", body="Werkvoorbereider 36 uur"):
    message = EmailMessage()
    message["From"] = sender
    message["To"] = "test@example.com"
    message["Subject"] = "Fictieve vacature"
    message["Message-ID"] = "<test-bridge@example.com>"
    message.set_content(body)
    return {"gmail_id": "testid123", "raw": base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")}


@pytest.fixture
def instance(monkeypatch, tmp_path):
    app = Flask(__name__)
    app.config.update(TESTING=True, MAX_CONTENT_LENGTH=20 * 1024 * 1024)
    db = Mock()
    importer = Mock(return_value=(uuid4(), True))
    monkeypatch.setattr(bridge, "import_message", importer)
    monkeypatch.setattr(bridge, "enqueue", Mock())
    monkeypatch.setattr(bridge, "run_one", Mock(return_value=True))
    monkeypatch.setattr(bridge, "refresh_notifications", Mock())
    monkeypatch.setattr(bridge, "worker_status", Mock())
    monkeypatch.setenv("NAAF_N8N_TOKEN", TOKEN)
    monkeypatch.setenv("NAAF_N8N_ALLOWED_SENDERS", "vacatures@example.com")
    monkeypatch.setenv("NAAF_N8N_AI_AUTOMATIC", "0")
    bridge.register_n8n(app, get_db=lambda: db, upload_dir=tmp_path,
                      ai_extract=Mock(), ai_error=ValueError, functions=["Werkvoorbereider"])
    return app.test_client(), db, importer


def auth():
    return {"Authorization": "Bearer " + TOKEN}


def test_disabled_and_unauthorized(instance, monkeypatch):
    client, db, importer = instance
    assert client.get("/api/n8n/status").status_code == 401
    assert client.post("/api/n8n/vacaturemail", json=envelope()).status_code == 401
    assert client.post("/api/n8n/werkvoorraad").status_code == 401
    assert client.get("/api/n8n/status", headers={"Authorization":"Bearer wrong"}).status_code == 401
    monkeypatch.delenv("NAAF_N8N_TOKEN")
    assert client.get("/api/n8n/status", headers=auth()).status_code == 503
    importer.assert_not_called()
    db.commit.assert_not_called()


def test_rejects_bad_mail_and_sender(instance, monkeypatch):
    client, db, importer = instance
    assert client.post("/api/n8n/vacaturemail", headers=auth(), json={"raw":"?"}).status_code == 400
    assert client.post("/api/n8n/vacaturemail", headers=auth(), json=envelope("wrong@example.com")).status_code == 403
    assert client.post("/api/n8n/vacaturemail", headers=auth(), json=envelope(body="")).status_code == 400
    monkeypatch.delenv("NAAF_N8N_ALLOWED_SENDERS")
    assert client.post("/api/n8n/vacaturemail", headers=auth(), json=envelope()).status_code == 503
    importer.assert_not_called()


def test_import_ok_and_retry(instance, monkeypatch):
    client, db, importer = instance
    data = envelope()
    response = client.post("/api/n8n/vacaturemail", headers=auth(), json=data)
    assert response.status_code == 201 and response.json["ok"] and response.json["created"]
    assert response.json["gmail_id"] == data["gmail_id"]
    assert response.headers["Cache-Control"] == "no-store"
    assert importer.call_args.args[1]["message_id"] == "<test-bridge@example.com>"
    bridge.enqueue.assert_not_called()
    monkeypatch.setenv("NAAF_N8N_AI_AUTOMATIC", "1")
    importer.return_value = (uuid4(), True)
    assert client.post("/api/n8n/vacaturemail", headers=auth(), json=data).status_code == 201
    bridge.enqueue.assert_called_once()
    importer.return_value = (uuid4(), False)
    response = client.post("/api/n8n/vacaturemail", headers=auth(), json=data)
    assert response.status_code == 200 and not response.json["created"]
    bridge.enqueue.assert_called_once()
    assert db.commit.call_count == 3


def test_import_failure_not_acknowledged(instance):
    client, db, importer = instance
    importer.side_effect = RuntimeError("PRIVATE")
    response = client.post("/api/n8n/vacaturemail", headers=auth(), json=envelope())
    assert response.status_code == 500 and not response.json["ok"]
    assert b"PRIVATE" not in response.data
    db.rollback.assert_called_once()


def test_maintenance_opt_in(instance, monkeypatch):
    client, db, importer = instance
    assert client.post("/api/n8n/werkvoorraad", headers=auth()).status_code == 200
    bridge.run_one.assert_not_called()
    bridge.refresh_notifications.assert_called_once()
    monkeypatch.setenv("NAAF_N8N_AI_AUTOMATIC", "1")
    monkeypatch.setenv("GROQ_API_KEY", "dummy")
    assert client.post("/api/n8n/werkvoorraad", headers=auth()).json["queue_job_processed"]
    bridge.run_one.assert_called_once()


def test_real_app_csrf_still_required(monkeypatch):
    monkeypatch.setenv("NAAF_SKIP_INIT", "1")
    monkeypatch.setenv("NAAF_N8N_TOKEN", TOKEN)
    import app
    client = app.app.test_client()
    assert client.post("/api/n8n/vacaturemail").status_code == 401
    assert client.post("/admin/inbox/import").status_code == 400
    assert client.post("/contact/bedrijf").status_code == 400
