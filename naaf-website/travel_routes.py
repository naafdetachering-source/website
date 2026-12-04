"""Indicatieve enkele autoreis tussen woonplaatscentra, nooit GPS of privéadres.

De beheerder kiest of goedgekeurde providers mogen worden gebruikt. Geen
publieke OSRM-demoserver is standaard ingesteld. Bij een fout blijft de afstand
onbekend; een handmatig bevestigde afstand wordt niet overschreven.
"""

from functools import lru_cache
import json
import math
import os
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


def safe_city(value):
    """Een losse plaatsnaam, zonder huisnummer, postcode, e-mail of URL."""
    city = str(value or "").strip()
    if not 2 <= len(city) <= 80 or not all(c.isalpha() or c in " -'’." for c in city):
        return None
    return city


def _get_json(url):
    # De endpoints komen uitsluitend uit vertrouwde serverconfiguratie, nooit uit een formulier.
    with urlopen(
        Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "NA AF route service".replace(" ", ""),
            },
        ),
        timeout=4,
    ) as response:
        return json.loads(response.read(256 * 1024))


def _base_url(value):
    if not value:
        raise ValueError("Routeprovider niet ingesteld.")
    p = urlsplit(value)
    # Alleen HTTPS of expliciet geconfigureerde interne HTTP-dienst (bijv. eigen OSRM).
    if (
        p.scheme not in ("https", "http")
        or not p.hostname
        or p.username
        or p.password
        or p.query
        or p.fragment
    ):
        raise ValueError("Ongeldige routeprovider.")
    return value.rstrip("/")


@lru_cache(maxsize=256)
def geocode_city(city, endpoint):
    """PDOK Free API: unieke exacte woonplaats, nooit een adresresultaat."""
    city = safe_city(city)
    if not city:
        raise ValueError("Geen eenduidige plaatsnaam.")
    url = (
        _base_url(endpoint)
        + "?"
        + urlencode(
            {
                "q": city,
                "fq": "type:woonplaats",
                "rows": 20,
                "fl": "woonplaatsnaam,centroide_ll,type",
            }
        )
    )
    result = _get_json(url)
    docs = result.get("response", {}).get("docs", [])
    matches = [
        d
        for d in docs
        if d.get("type") == "woonplaats"
        and str(d.get("woonplaatsnaam", "")).casefold() == city.casefold()
    ]
    if len(matches) != 1:
        raise ValueError("Plaatsnaam niet uniek.")
    m = re.fullmatch(
        r"POINT\(([\d.-]+) ([\d.-]+)\)", matches[0].get("centroide_ll", "")
    )
    if not m:
        raise ValueError("Geen locatiecentrum gevonden.")
    lon, lat = map(float, m.groups())
    if not (3 <= lon <= 8 and 50 <= lat <= 54):
        raise ValueError("Locatie buiten Nederlands routegebied.")
    return lon, lat


def configured():
    return bool(
        os.environ.get("ROUTE_GEOCODER_URL") and os.environ.get("ROUTE_OSRM_URL")
    )


def route_distance(origin, destination):
    """OSRM autoprofile; rond conservatief naar boven af. Resultaat in km."""
    a = geocode_city(origin, os.environ.get("ROUTE_GEOCODER_URL", ""))
    b = geocode_city(destination, os.environ.get("ROUTE_GEOCODER_URL", ""))
    coords = f"{a[0]},{a[1]};{b[0]},{b[1]}"
    result = _get_json(
        _base_url(os.environ.get("ROUTE_OSRM_URL", ""))
        + f"/route/v1/driving/{coords}?overview=false&steps=false"
    )
    if result.get("code") != "Ok" or not result.get("routes"):
        raise ValueError("Geen autoroute beschikbaar.")
    meters = float(result["routes"][0]["distance"])
    if not math.isfinite(meters) or not 0 <= meters <= 1000000:
        raise ValueError("Ongeldige routeafstand.")
    return math.ceil(meters / 1000)


def distance_for_person(record, person, job):
    """Negeer verouderde schattingen als bronplaatsen zijn gewijzigd."""
    if not record:
        return {"distance_km": None, "distance_source": None}
    source = record.get("distance_source") or "manual"
    if source != "manual":
        if record.get("origin_city") != safe_city(
            person.get("woonplaats")
        ) or record.get("destination_city") != safe_city(job.get("locatie")):
            return {"distance_km": None, "distance_source": None}
    elif record.get("origin_city") is not None and record["origin_city"] != person.get(
        "woonplaats"
    ):
        return {"distance_km": None, "distance_source": None}
    elif record.get("destination_city") is not None and record[
        "destination_city"
    ] != job.get("locatie"):
        return {"distance_km": None, "distance_source": None}
    return {"distance_km": record["distance_km"], "distance_source": source}


def save_estimates(db, job, people, limit=5):
    """Maximaal 5 nieuwe berekeningen per expliciete actie; mislukte blijven onbekend."""
    destination = safe_city(job.get("locatie"))
    if not configured() or not destination:
        raise ValueError(
            "Stel routeproviders in en gebruik een eenduidige vacatureplaats."
        )
    total, failed = 0, 0
    for p in people:
        if total + failed >= limit:
            break
        if p.get("distance_km") is not None:
            continue
        origin = safe_city(p.get("woonplaats"))
        if not origin:
            continue
        try:
            km = route_distance(origin, destination)
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OSError,
            OverflowError,
        ):
            failed += 1
            continue
        saved = db.execute(
            """INSERT INTO naaf_match_distances(opdracht_id,professional_id,distance_km,distance_source,calculated_at,origin_city,destination_city)
          VALUES (%s,%s,%s,'estimate',now(),%s,%s)
          ON CONFLICT(opdracht_id,professional_id) DO UPDATE SET distance_km=EXCLUDED.distance_km,distance_source='estimate',calculated_at=now(),origin_city=EXCLUDED.origin_city,destination_city=EXCLUDED.destination_city
          WHERE naaf_match_distances.distance_source<>'manual' RETURNING professional_id""",
            (job["id"], p["id"], km, origin, destination),
        ).fetchone()
        if saved:
            total += 1
        else:
            failed += 1
    db.commit()
    return total, failed
