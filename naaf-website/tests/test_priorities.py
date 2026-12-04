"""Unit tests voor beveiliging en routes; geen externe API-aanroepen."""

import os
from account_security import totp_step, token_hash
from travel_routes import safe_city, route_distance, distance_for_person, geocode_city
from workflow import score_candidate
from datetime import date, datetime, timezone


def test_totp_rfc6238():
    # RFC 6238 testvector SHA1, laatste zes cijfers van 94287082.
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp_step(secret, "287082", now=59) == 1
    assert totp_step(secret, "000000", now=59) is None
    assert totp_step("invalid", "287082", now=59) is None
    assert len(token_hash("test")) == 64


def test_only_city_names():
    assert safe_city("Den Haag") == "Den Haag"
    assert safe_city("Haarlem, op locatie") is None
    assert safe_city("Straat 32") is None
    assert safe_city("1234 AB") is None
    assert safe_city("https://example.com") is None


def test_geocoder_route_mock(monkeypatch):
    import travel_routes

    monkeypatch.setenv("ROUTE_GEOCODER_URL", "https://geo.example.test/free")
    monkeypatch.setenv("ROUTE_OSRM_URL", "https://router.example.test")
    geocode_city.cache_clear()

    def fake(url):
        if "free?" in url:
            city = "Haarlem" if "Haarlem" in url else "Amsterdam"
            return {
                "response": {
                    "docs": [
                        {
                            "type": "woonplaats",
                            "woonplaatsnaam": city,
                            "centroide_ll": (
                                "POINT(4.65 52.38)"
                                if city == "Haarlem"
                                else "POINT(4.90 52.36)"
                            ),
                        }
                    ]
                }
            }
        assert "/route/v1/driving/" in url
        return {"code": "Ok", "routes": [{"distance": 21123}]}

    monkeypatch.setattr(travel_routes, "_get_json", fake)
    assert route_distance("Haarlem", "Amsterdam") == 22
    geocode_city.cache_clear()


def test_stale_estimate_and_manual():
    p = {"woonplaats": "Haarlem"}
    j = {"locatie": "Amsterdam"}
    r = {
        "distance_source": "estimate",
        "distance_km": 25,
        "origin_city": "Haarlem",
        "destination_city": "Amsterdam",
    }
    assert distance_for_person(r, p, j)["distance_km"] == 25
    assert distance_for_person(r, {"woonplaats": "Utrecht"}, j)["distance_km"] is None
    assert (
        distance_for_person({"distance_km": 25, "distance_source": "manual"}, p, j)[
            "distance_source"
        ]
        == "manual"
    )


def test_estimated_distance_not_hard_rejection():
    job = {
        "functiegebied": "Elektromonteur",
        "locatie": "Amsterdam",
        "uren_min": 36,
        "werkvorm": "Op locatie",
    }
    person = {
        "hotlist": True,
        "beschikbaarheid": "2026-12-04",
        "available_confirmed_at": datetime(2026, 12, 4, tzinfo=timezone.utc),
        "desired_functions": "Elektromonteur",
        "desired_regions": "Amsterdam",
        "max_distance_km": 20,
        "distance_km": 25,
        "distance_source": "estimate",
        "hours_min": 32,
        "hours_max": 40,
    }
    result = score_candidate(job, person, date(2026, 12, 4))
    assert result is not None and any(
        "Indicatieve autoreis" in reason for reason in result["reasons"]
    )
    assert (
        score_candidate(job, {**person, "distance_source": "manual"}, date(2026, 12, 4))
        is None
    )


def test_backup_creates_only_encrypted_artifact(tmp_path, monkeypatch):
    """Test back-uporkestratie zonder echte leeftijdsleutel/extern bestand; subprocessen gemockt."""
    import tarfile
    import json
    from pathlib import Path
    import backup

    source = tmp_path / "private"
    source.mkdir(mode=0o700)
    (source / "cv.pdf").write_bytes(b"fictief cv")
    target = tmp_path / "backups"
    monkeypatch.setenv("UPLOAD_FOLDER", str(source))
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost/test")
    monkeypatch.setenv("BACKUP_AGE_RECIPIENT", "age1_test_only")
    monkeypatch.setattr(backup.shutil, "which", lambda value: "/test/" + value)
    old_umask = os.umask(0o077)
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command[0])
        if command[0] == "pg_dump":
            Path(command[-1]).write_bytes(b"mock pg dump")
        else:
            assert command[:2] == ["age", "-r"]
            with tarfile.open(command[-1], "r:gz") as tar:
                assert set(tar.getnames()) == {
                    "public.dump",
                    "manifest.json",
                    "private/cv.pdf",
                }
                manifest = json.load(tar.extractfile("manifest.json"))
                assert "cv.pdf" in manifest["files"]
            Path(command[command.index("-o") + 1]).write_bytes(
                b"mock encrypted file, not actual encryption"
            )

    monkeypatch.setattr(backup.subprocess, "run", fake_run)
    try:
        result = backup.create_backup(target)
    finally:
        os.umask(old_umask)
    assert calls == ["pg_dump", "age"]
    assert result.suffix == ".age"
    assert result.stat().st_mode & 0o777 == 0o600
    assert list(target.iterdir()) == [result]
