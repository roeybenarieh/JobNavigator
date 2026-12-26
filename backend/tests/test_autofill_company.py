"""The employer the autofill prompt names. On a job board the page hostname is the board, so the employer comes from the board URL."""
import pytest
from backend.models.db import Setting, Persona
from backend.seed import DEFAULT_SETTINGS

FRAME_URL = "https://www.comeet.co/jobs/57.001/E7.37E/apply?company-name=arpeely&company-uid=57.001&position-uid=E7.37E&position-slug=senior-back-end-developer&embedded=true"


@pytest.mark.parametrize("company,page_url,expected", [
    # Comeet hosts the posting: the hostname is the board, the employer is the slug.
    ("comeet.com", "https://www.comeet.com/jobs/arpeely/57.001/senior-back-end-developer/E7.37E", "Arpeely"),
    # Greenhouse's og:site_name is the board's own brand.
    ("Greenhouse", "https://job-boards.greenhouse.io/duolingo/jobs/8730683002", "Duolingo"),
    # The hostname of a Lever board.
    ("jobs.lever.co", "https://jobs.lever.co/matterport/1a2b3c4d-5e6f", "Matterport"),
    # An employer named on the page (JSON-LD hiringOrganization) beats the board slug.
    ("Vercel Inc.", "https://job-boards.greenhouse.io/vercel/jobs/6163585004", "Vercel Inc."),
    # A company's own careers site keeps its hostname.
    ("careers.duolingo.com", "https://careers.duolingo.com/jobs/8730683002", "careers.duolingo.com"),
    # A board brand with no employer in the URL is dropped, not named.
    ("Greenhouse", "https://example.com/careers/pm", ""),
    # A Comeet hostname on a page that is not a posting names no employer.
    ("comeet.com", "https://www.comeet.com/jobs/arpeely", ""),
    # Comeet's embedded application form (where the Personal note field is) runs on comeet.co
    # and names the employer in its company-name query parameter.
    ("comeet.co", FRAME_URL, "Arpeely"),
    ("", "", ""),
    (None, None, ""),
])
def test_prompt_company(company, page_url, expected):
    from backend.api.routes_autofill import _prompt_company
    assert _prompt_company(company, page_url) == expected


@pytest.mark.parametrize("position,page_url,expected", [
    # The application frame's og:title is the literal "null"; its position-slug names the role.
    ("null", FRAME_URL, "Senior Back End Developer"),
    ("undefined", FRAME_URL, "Senior Back End Developer"),
    # A real title is kept as the page gives it.
    ("Job opportunity: Senior Back-End Developer at Arpeely",
     "https://www.comeet.com/jobs/arpeely/57.001/senior-back-end-developer/E7.37E",
     "Job opportunity: Senior Back-End Developer at Arpeely"),
    # Nothing to name.
    ("null", "", ""),
    ("", "", ""),
    (None, None, ""),
])
def test_prompt_position(position, page_url, expected):
    from backend.api.routes_autofill import _prompt_position
    assert _prompt_position(position, page_url) == expected


def _seed(test_db):
    test_db.add(Setting(key="dashboard_api_key", value=""))
    test_db.add(Setting(key="autofill_prompt", value=DEFAULT_SETTINGS["autofill_prompt"][0]))
    test_db.add(Setting(key="autofill_default_length", value=DEFAULT_SETTINGS["autofill_default_length"][0]))
    test_db.add(Persona(id=1, contact={"name": "V"}, preferences={"tone": "plain"},
                        resume_content={"summary": "fintech PM"}, work_auth={},
                        qa_bank=[{"question": "Why fintech?", "answer": "Because payments."}]))
    test_db.commit()


def test_comeet_posting_is_drafted_for_the_employer_not_the_board(api_client, test_db, monkeypatch):
    _seed(test_db)
    prompts = []

    async def fake(prompt, system, max_tokens=400, cached_prefix=None):
        prompts.append((cached_prefix or "") + prompt)
        return {"text": '{"answer": "Hi"}', "usage": {}}
    monkeypatch.setattr("backend.api.routes_autofill.call_autofill_llm", fake, raising=True)

    r = api_client.post("/api/autofill/answer", json={
        "question": "Personal note", "company": "comeet.com",
        "position": "Job opportunity: Senior Back-End Developer at Arpeely",
        "url": "https://www.comeet.com/jobs/arpeely/57.001/senior-back-end-developer/E7.37E"})
    assert r.status_code == 200
    assert "TARGET: Arpeely - Job opportunity" in prompts[0]
    assert "comeet.com" not in prompts[0]


def test_comeet_application_frame_is_drafted_for_the_employer(api_client, test_db, monkeypatch):
    _seed(test_db)
    prompts = []

    async def fake(prompt, system, max_tokens=400, cached_prefix=None):
        prompts.append((cached_prefix or "") + prompt)
        return {"text": '{"answer": "Hi"}', "usage": {}}
    monkeypatch.setattr("backend.api.routes_autofill.call_autofill_llm", fake, raising=True)

    r = api_client.post("/api/autofill/answer", json={
        "question": "Personal note", "company": "comeet.co", "position": "null", "url": FRAME_URL})
    assert r.status_code == 200
    assert "TARGET: Arpeely - Senior Back End Developer" in prompts[0]
    assert "comeet" not in prompts[0].lower()
