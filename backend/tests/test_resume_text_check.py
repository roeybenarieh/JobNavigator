"""The résumé parse check: the details a résumé states are looked for in the text of its PDF and Word files."""
import io
import uuid

import docx as python_docx
import pytest

from backend.analyzer.resume_text_check import (check_docx, check_pdf, docx_parts, intended_details, pdf_text)
from backend.api import routes_resumes
from backend.api.routes_resumes import DOCX_MISSING_DETAIL, _build_docx
from backend.models.db import Resume
from backend.tests.r4_support import client, make_job  # noqa: F401

DATA = {
    "header": {"name": "Dana Okonkwo", "title": "Senior Product Manager",
               "contact_items": [{"text": "dana@example.com", "url": "mailto:dana@example.com"},
                                 {"text": "Berlin", "url": ""}]},
    "summary": "Product leader.",
    "experience": [{"title": "PM", "company": "Acme", "location": "Berlin", "date": "2020 - 2024",
                    "description": "Ran the platform.", "bullets": ["Cut cost 20%"]}],
    "skills": {"Languages": "Go, Python"},
    "education": [{"school": "TU Berlin", "location": "Berlin", "degree": "BSc CS"}],
    "projects": [],
    "publications": [],
}
PDF_LINES = ["Dana Okonkwo", "dana@example.com", "Berlin", "Product leader.", "PM", "Acme", "2020 - 2024", "Cut cost 20%", "TU Berlin", "BSc CS", "Go, Python"]


def make_pdf(lines):
    """A one-page PDF with the given ASCII lines in Helvetica, built by hand so no PDF library is needed."""
    def escape(text):
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = "BT /F1 11 Tf 56 760 Td " + " ".join(f"({escape(line)}) Tj 0 -16 Td" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def _resume(test_db, data=None):
    resume = Resume(id=uuid.uuid4(), name="Base CV", is_base=True, template="inter", page_format="letter",
                    json_data=data or DATA)
    test_db.add(resume)
    test_db.commit()
    return resume


def _patch_pdf(monkeypatch, lines):
    async def fake_render(html, **options):
        return make_pdf(lines)

    monkeypatch.setattr(routes_resumes, "_render_pdf", fake_render)


# ── what the résumé states ───────────────────────────────────────────────────

def test_intended_details_lists_what_a_reader_should_find():
    assert intended_details(DATA) == [
        ("Name", "Dana Okonkwo"), ("Contact", "dana@example.com"), ("Contact", "Berlin"),
        ("Summary", "Product leader."), ("Job title", "PM"), ("Company", "Acme"), ("Year", "2020"), ("Year", "2024"),
        ("Achievement", "Cut cost 20%"),
        ("School", "TU Berlin"), ("Degree", "BSc CS"),
        ("Skill", "Go"), ("Skill", "Python"),
    ]


def test_skills_are_checked_as_individual_searchable_details():
    details = intended_details({"skills": {"Languages": "Python, Go", "Tools": ["Kubernetes", "Docker"]}})
    assert ("Skill", "Python") in details
    assert ("Skill", "Kubernetes") in details
    result = check_pdf(details, "Python Go Docker")
    assert {"kind": "Skill", "text": "Kubernetes"} in result["missing"]


def test_summary_and_experience_bullets_are_checked_without_bold_markup():
    details = intended_details({"summary": "Product leader", "experience": [{"bullets": ["Cut cost **20%**"]}]})
    assert ("Summary", "Product leader") in details
    assert ("Achievement", "Cut cost 20%") in details
    result = check_pdf(details, "Product leader")
    assert {"kind": "Achievement", "text": "Cut cost 20%"} in result["missing"]


def test_a_missing_or_malformed_résumé_states_nothing():
    assert intended_details(None) == []
    assert intended_details({"header": "Dana", "experience": "x", "education": [None, 3]}) == []


# ── matching ─────────────────────────────────────────────────────────────────

def test_matching_ignores_case_dashes_spaces_and_ligatures():
    text = "SENIOR \u2013 Software\u00a0Engineer, ﬁnance"
    result = check_pdf([("Job title", "Senior - software engineer"), ("Job title", "finance")], text)
    assert result["missing"] == []
    assert result["found"] == 2


def test_a_detail_the_text_lacks_is_reported_as_missing():
    result = check_pdf(intended_details(DATA), "Dana Okonkwo\nPM at Acme")
    assert {"kind": "Contact", "text": "dana@example.com"} in result["missing"]
    assert result["found"] == result["total"] - len(result["missing"])


@pytest.mark.parametrize("text, warning", [
    ("", "no_text"),
    ("   \n  ", "no_text"),
    ("Dana Okonkwo (cid:14) (cid:31)", "glyphs"),
    ("S o f t w a r e engineer", "spaced"),
])
def test_unreadable_or_spaced_out_text_is_flagged(text, warning):
    assert warning in check_pdf([("Name", "Dana Okonkwo")], text)["warnings"]


def test_ordinary_text_has_no_warnings():
    assert check_pdf([("Name", "Dana Okonkwo")], "Dana Okonkwo\nSoftware engineer in Berlin")["warnings"] == []


# ── the files ────────────────────────────────────────────────────────────────

def test_a_made_pdf_reads_back_its_lines_with_parentheses():
    assert "Acme (Berlin)" in pdf_text(make_pdf(["Dana Okonkwo", "Acme (Berlin)"]))


def test_a_pdf_with_the_résumés_details_reads_back_complete():
    result = check_pdf(intended_details(DATA), pdf_text(make_pdf(PDF_LINES)))
    assert result["missing"] == [] and result["warnings"] == []


def test_a_pdf_without_text_reads_as_no_text():
    result = check_pdf(intended_details(DATA), pdf_text(make_pdf([])))
    assert result["found"] == 0 and result["warnings"] == ["no_text"]


def test_the_word_file_the_app_makes_contains_every_detail():
    body, headers = docx_parts(_build_docx(DATA, "letter"))
    result = check_docx(intended_details(DATA), body, headers)
    assert result["missing"] == [], result["missing"]


def test_details_only_in_the_word_header_or_footer_are_flagged():
    document = python_docx.Document()
    document.add_paragraph("Experience")
    document.sections[0].footer.paragraphs[0].text = "Dana Okonkwo"
    buffer = io.BytesIO()
    document.save(buffer)
    body, headers = docx_parts(buffer.getvalue())
    result = check_docx([("Name", "Dana Okonkwo")], body, headers)
    assert result["missing"] == [{"kind": "Name", "text": "Dana Okonkwo"}]
    assert result["header_only"] == ["Dana Okonkwo"]
    assert "header_only" in result["warnings"]


# ── the endpoint ─────────────────────────────────────────────────────────────

def test_the_parse_check_reads_both_files_back(client, test_db, monkeypatch):
    _patch_pdf(monkeypatch, PDF_LINES)
    response = client.get(f"/api/resumes/{_resume(test_db).id}/parse-check")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["pdf"]["missing"] == [] and body["docx"]["missing"] == []
    assert body["details"] == body["pdf"]["total"] == body["docx"]["total"]
    assert body["note"]


def test_a_detail_missing_from_the_pdf_is_named(client, test_db, monkeypatch):
    _patch_pdf(monkeypatch, [line for line in PDF_LINES if line != "Acme"])
    body = client.get(f"/api/resumes/{_resume(test_db).id}/parse-check").json()
    assert body["pdf"]["missing"] == [{"kind": "Company", "text": "Acme"}]
    assert body["docx"]["missing"] == []


def test_a_failed_pdf_render_is_reported_and_the_word_check_still_runs(client, test_db, monkeypatch):
    async def no_browser(html, **options):
        raise RuntimeError("no browser")

    monkeypatch.setattr(routes_resumes, "_render_pdf", no_browser)
    body = client.get(f"/api/resumes/{_resume(test_db).id}/parse-check").json()
    assert body["pdf"] == {"error": "The PDF could not be made or read."}
    assert body["docx"]["missing"] == []


def test_a_missing_word_library_is_reported_as_such(client, test_db, monkeypatch):
    _patch_pdf(monkeypatch, PDF_LINES)

    def no_docx(*args, **kwargs):
        raise ImportError("python-docx")

    monkeypatch.setattr(routes_resumes, "_build_docx", no_docx)
    body = client.get(f"/api/resumes/{_resume(test_db).id}/parse-check").json()
    assert body["docx"] == {"error": DOCX_MISSING_DETAIL}
    assert body["pdf"]["missing"] == []


def test_parse_check_does_not_expose_another_accounts_resume(client, test_db):
    from backend.accounts.context import use_account
    from backend.models.db import Account

    account = Account(name="Another account", role="member")
    test_db.add(account)
    test_db.commit()
    with use_account(account.id):
        resume_id = str(_resume(test_db).id)
    test_db.expunge_all()
    assert client.get(f"/api/resumes/{resume_id}/parse-check").status_code == 404
