from pathlib import Path
from jinja2 import Environment, FileSystemLoader


def test_vacaturetekst():
    env = Environment(loader=FileSystemLoader(Path(__file__).parents[1] / "templates"), autoescape=True)
    env.filters["tarief_weergave"] = str
    tpl = env.get_template("_vacaturetekst.html")
    for preview in (True, False):
        html = tpl.render(preview=preview, opdracht=dict(titel="Monteur", locatie="Eindhoven",
            uren="32 uur", omschrijving="Eerste alinea.\\r\\n\\r\\nTweede alinea.",
            notities="intern-geheim"), eisen=["Mbo 4"], wensen=["AutoCAD"], werkzaamheden=["Plannen"])
        assert "<p>Eerste alinea.</p>" in html and "<p>Tweede alinea.</p>" in html
        assert html.index("Eindhoven") < html.index("32 uur") < html.index("Plannen") < html.index("Mbo 4") < html.index("AutoCAD")
        assert "intern-geheim" not in html and "Certificaten" not in html
    assert "&lt;b&gt;" in tpl.render(opdracht=dict(titel="<b>", omschrijving="Test"))
