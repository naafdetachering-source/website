"""Beveiligingshelpers voor links, uploads en private bestanden."""

import os
import re
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from werkzeug.utils import secure_filename

MAX_UPLOAD = 8 * 1024 * 1024


def safe_next(value, fallback):
    """Sta na inloggen alleen een interne redirect toe, nooit een externe URL."""
    if (
        not value
        or not isinstance(value, str)
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(ord(c) < 32 for c in value)
    ):
        return fallback
    try:
        split = urlsplit(value)
        return value if not split.scheme and not split.netloc else fallback
    except ValueError:
        return fallback


def safe_link(value):
    """Accepteer alleen geldige HTTP(S)-links zonder ingebouwde inloggegevens."""
    if not value:
        return ""
    try:
        u = urlsplit(value)
        return (
            value
            if u.scheme in ("https", "http")
            and u.hostname
            and not u.username
            and not u.password
            else ""
        )
    except ValueError:
        return ""


def extension(filename):
    return (
        str(filename or "").rsplit(".", 1)[-1].lower()
        if "." in str(filename or "")
        else ""
    )


def validate_upload(file, allowed):
    """Controleer grootte, extensie en bestandsinhoud vóór het opslaan."""
    ext = extension(file.filename)
    if ext not in allowed:
        return False
    stream = file.stream
    stream.seek(0)
    head = stream.read(16)
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    if not 0 < size <= MAX_UPLOAD:
        return False
    if ext == "pdf":
        return head.startswith(b"%PDF-")
    if ext == "doc":
        return head.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    if ext == "docx":
        try:
            with zipfile.ZipFile(stream) as archive:
                names = set(archive.namelist())
                return (
                    "[Content_Types].xml" in names
                    and "word/document.xml" in names
                    and sum(i.file_size for i in archive.infolist()) < 80 * 1024 * 1024
                )
        except (ValueError, zipfile.BadZipFile, OSError):
            return False
        finally:
            stream.seek(0)
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return False


def safe_original(filename):
    ext = extension(filename)
    safe = secure_filename(filename or "")
    return safe[:200] if "." in safe and extension(safe) == ext else "bestand." + ext


def private_path(root, key):
    """Voorkom dat een bestandsnaam naar een andere map verwijst."""
    if not key or Path(key).name != key or key in (".", ".."):
        raise ValueError("Ongeldige bestandsnaam.")
    return Path(root) / key


def store_upload(file, root):
    """Sla onder een willekeurige naam op met leesrechten uitsluitend voor de eigenaar."""
    name = uuid.uuid4().hex + "." + extension(file.filename)
    path = private_path(root, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            file.save(stream)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return name, safe_original(file.filename)
