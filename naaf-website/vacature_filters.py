"""Zoeken, filteren en sorteren van openbare technische vacatures.

Dit bestand kent geen Flask, Supabase of e-mail. Het krijgt uitsluitend de
openbare opdrachten die app.py heeft opgehaald. Daardoor is de logica zelfstandig
te testen en eenvoudig te wijzigen zonder de database aan te passen.
"""

from collections.abc import Iterable, Mapping
from typing import Any
import unicodedata

# De namen komen overeen met de velden in templates/opdrachten.html.
FILTER_VELDEN = (
    "q",
    "functie",
    "sector",
    "locatie",
    "contractvorm",
    "ervaring",
    "werkvorm",
    "ploegendienst",
    "min_tarief",
    "min_salaris",
    "max_uren",
    "sorteer",
)
EXTRA_FILTERS = (
    "ervaring",
    "werkvorm",
    "ploegendienst",
    "min_tarief",
    "min_salaris",
    "max_uren",
)
ZOEKVELDEN = (
    "titel",
    "samenvatting",
    "omschrijving",
    "functiegebied",
    "locatie",
    "sector",
    "werkzaamheden_json",
    "certificaten_json",
    "eisen_json",
    "wensen_json",
)


def normaliseer(waarde: Any) -> str:
    """Vergelijk trefwoorden hoofdletter- en accentongevoelig (bijv. België)."""
    tekst = unicodedata.normalize("NFKD", str(waarde or "").casefold())
    return "".join(letter for letter in tekst if not unicodedata.combining(letter))


def niet_negatief_getal(waarde: Any) -> int | None:
    """Leeg, ongeldig of negatief betekent: geen bruikbare numerieke waarde."""
    try:
        getal = int(str(waarde).strip())
    except (ValueError, TypeError):
        return None
    return getal if getal >= 0 else None


def lees_filters(parameters: Mapping[str, str]) -> dict[str, str]:
    """Neem alleen de bekende filters over uit de URL; begrens tekstinvoer."""
    filters = {naam: parameters.get(naam, "").strip()[:200] for naam in FILTER_VELDEN}
    for naam in ("min_tarief", "min_salaris", "max_uren"):
        getal = niet_negatief_getal(filters[naam])
        if getal is None or (naam == "max_uren" and getal > 60):
            filters[naam] = ""
        else:
            filters[naam] = str(getal)
    if filters["sorteer"] not in ("nieuwste", "deadline"):
        filters["sorteer"] = "nieuwste"
    return filters


def past_bij_filters(opdracht: Mapping[str, Any], filters: Mapping[str, str]) -> bool:
    """Alle gekozen voorwaarden moeten passen; onbekende uren/tarieven vallen af."""
    zoektekst = normaliseer(
        " ".join(str(opdracht.get(veld) or "") for veld in ZOEKVELDEN)
    )
    # Meerdere trefwoorden mogen in verschillende vacaturevelden staan.
    if not all(woord in zoektekst for woord in normaliseer(filters["q"]).split()):
        return False

    exacte_velden = {
        "functie": "functiegebied",
        "sector": "sector",
        "locatie": "locatie",
        "ervaring": "ervaringsniveau",
        "werkvorm": "werkvorm",
        "ploegendienst": "ploegendienst",
    }
    for filter_naam, database_veld in exacte_velden.items():
        gekozen = filters[filter_naam]
        if gekozen and normaliseer(gekozen) != normaliseer(opdracht.get(database_veld)):
            return False

    # Een opdracht kan meerdere contractvormen hebben, opgeslagen als een kommagescheiden lijst.
    contracten = {
        normaliseer(contract.strip())
        for contract in str(opdracht.get("contractvorm") or "").split(",")
    }
    if (
        filters["contractvorm"]
        and normaliseer(filters["contractvorm"]) not in contracten
    ):
        return False

    for filter_naam, database_veld in (
        ("min_tarief", "tarief_uur"),
        ("min_salaris", "salaris_max"),
    ):
        minimum = niet_negatief_getal(filters[filter_naam])
        waarde = niet_negatief_getal(opdracht.get(database_veld))
        if minimum is not None and (waarde is None or waarde < minimum):
            return False

    maximum = niet_negatief_getal(filters["max_uren"])
    minimumuren = niet_negatief_getal(opdracht.get("uren_min"))
    if maximum is not None and (minimumuren is None or minimumuren > maximum):
        return False
    return True


def filter_opdrachten(
    opdrachten: Iterable[dict[str, Any]], filters: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Filter eerst; sorteer daarna desgewenst op de dichtstbijzijnde deadline."""
    resultaat = [
        opdracht for opdracht in opdrachten if past_bij_filters(opdracht, filters)
    ]
    if filters["sorteer"] == "deadline":
        resultaat.sort(
            key=lambda opdracht: opdracht.get("sollicitatie_deadline") or "9999-12-31"
        )
    return resultaat
