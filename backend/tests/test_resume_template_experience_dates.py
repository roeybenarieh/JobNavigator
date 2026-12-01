"""Experience dates entered in the editor appear in every résumé template."""
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader


TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "resume_templates"
TEMPLATES = sorted(p.name for p in TEMPLATES_DIR.iterdir()
                   if (p / "template.html.j2").exists())


@pytest.mark.parametrize("name", TEMPLATES)
@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        ({"date": "Jan 2022 - Present"}, "Jan 2022 - Present"),
        ({"dates": "2018 - 2021"}, "2018 - 2021"),
        ({"date": "", "dates": "2018 - 2021"}, "2018 - 2021"),
        ({"date": "Jan 2022 - Present", "dates": "2018 - 2021"}, "Jan 2022 - Present"),
    ],
)
def test_experience_date_is_rendered(name, dates, expected):
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR / name)))
    env.filters["bold"] = lambda text: text
    html = env.get_template("template.html.j2").render(
        header={"name": "Candidate", "contact_items": []},
        summary="", experience=[{"title": "Engineer", "company": "Example", **dates}],
        skills={}, education=[], projects=[], publications=[],
        page_format="letter", fonts_base="", fonts={},
    )

    assert expected in html
    if dates.get("date") and dates.get("dates"):
        assert dates["dates"] not in html
