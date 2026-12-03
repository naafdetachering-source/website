"""Tests voor de vacaturezoeker; alle gegevens hieronder zijn fictief."""

import pytest

from vacature_filters import filter_opdrachten, lees_filters


@pytest.fixture
def vacatures():
    return [
        {
            "id": 3,
            "titel": "Elektromonteur",
            "functiegebied": "Elektromonteur",
            "sector": "Installatie- en elektrotechniek",
            "locatie": "Haarlem",
            "contractvorm": "ZZP, Detachering",
            "salaris_max": 4200,
            "tarief_uur": 65,
            "uren_min": 32,
            "werkvorm": "Op locatie",
            "ervaringsniveau": "Medior",
            "ploegendienst": "nee",
            "eisen_json": '["VCA", "NEN 3140"]',
            "sollicitatie_deadline": "2027-01-15",
        },
        {
            "id": 2,
            "titel": "Onderhoudsmonteur",
            "functiegebied": "Onderhoudsmonteur",
            "sector": "Industrie en onderhoud",
            "locatie": "België",
            "contractvorm": "Detachering",
            "uren_min": 40,
            "werkvorm": "Hybride",
            "ervaringsniveau": "Senior",
            "ploegendienst": "ja",
            "sollicitatie_deadline": "2027-01-10",
        },
    ]


@pytest.mark.parametrize(
    ("parameters", "verwacht"),
    [
        ({}, [3, 2]),
        ({"q": "haarlem vca"}, [3]),
        ({"q": "monteur belgie"}, [2]),
        ({"functie": "Elektromonteur", "locatie": "Haarlem"}, [3]),
        ({"sector": "Industrie en onderhoud", "ploegendienst": "ja"}, [2]),
        ({"contractvorm": "Detachering"}, [3, 2]),
        ({"contractvorm": "ZZP"}, [3]),
        ({"contractvorm": "Z"}, []),
        ({"werkvorm": "Hybride", "ervaring": "Senior"}, [2]),
        ({"max_uren": "32"}, [3]),
        ({"min_tarief": "60", "min_salaris": "4000"}, [3]),
        ({"min_tarief": "0"}, [3]),
        ({"min_salaris": "5000"}, []),
        ({"sorteer": "deadline"}, [2, 3]),
        ({"q": "niet-bestaand"}, []),
        ({"max_uren": "-3", "sorteer": "onbekend"}, [3, 2]),
    ],
)
def test_filters(vacatures, parameters, verwacht):
    resultaat = filter_opdrachten(vacatures, lees_filters(parameters))
    assert [vacature["id"] for vacature in resultaat] == verwacht


def test_vacaturepagina_met_gecombineerde_filters(monkeypatch, vacatures):
    monkeypatch.setenv("NAAF_SKIP_INIT", "1")
    import app

    # De route wordt zonder live database getest; de zoeklogica is wel echt.
    monkeypatch.setattr(app, "get_db", lambda: None)
    monkeypatch.setattr(app, "haal_actieve_opdrachten", lambda _db: vacatures)
    client = app.app.test_client()
    response = client.get("/opdrachten?q=Haarlem+VCA&max_uren=32")
    assert response.status_code == 200
    assert b"Elektromonteur" in response.data
    assert b"1</strong> opdracht gevonden" in response.data
    assert b"Filters wissen" in response.data
    assert b"Meer filters" in response.data
    assert b'name="locatie"' in response.data
    assert b"jobs-search-submit" in response.data
    assert b"jobs-more-submit" in response.data
