"""The stored job posting in the autofill prompt: found from the form's URL, fenced as data, capped, and sent only where the prompt has {job_description}."""
from backend.api.routes_autofill import _build_autofill_prompt
from backend.models.db import Job, Persona, Setting
from backend.scraper._shared.postings import posting_key
from backend.seed import DEFAULT_SETTINGS, cleanup_removed_settings

FRAME_URL = ("https://www.comeet.co/jobs/57.001/E7.37E/apply?company-name=arpeely"
             "&company-uid=57.001&position-uid=E7.37E&position-slug=senior-back-end-developer&embedded=true")
POSTING = "Own backend features end-to-end.\nNice to Have\nPython backend experience."
OLD_TEMPLATE = ('You write answers as the candidate.\nCANDIDATE PROFILE:\n{persona}\n'
                'TARGET: {company} - {position}\nQUESTION: {question}\n\n'
                'Return ONLY this JSON:\n{"answer": "..."}')
FRAME_BODY = {"question": "Personal note", "company": "comeet.co", "position": "null",
              "url": FRAME_URL, "max_chars": 250}


def _seed(db, template=DEFAULT_SETTINGS["autofill_prompt"][0]):
    db.add(Setting(key="autofill_prompt", value=template))
    db.add(Setting(key="autofill_default_length", value="250"))
    db.add(Persona(id=1, contact={"name": "V"}, work_auth={}, demographics={}, compensation={},
                   preferences={"tone": "plain"}, resume_content={"summary": "fintech PM"},
                   qa_bank=[{"question": "Why fintech?", "answer": "Because payments."}]))
    db.commit()


def _job(db, *, key=None, url=None, description=POSTING):
    db.add(Job(external_id=f"test-{key or url}", company="Arpeely", title="Senior Back-End Developer",
               url=url or "https://www.comeet.com/jobs/arpeely/57.001/senior-back-end-developer/E7.37E",
               source="direct", status="new", seen=False, saved=False,
               description=description, posting_key=key))
    db.commit()


def _prompt(body):
    built = _build_autofill_prompt(body)
    return (built["cached_prefix"] or "") + built["suffix"]


def test_comeet_form_frame_has_the_same_key_as_the_posting():
    assert posting_key(FRAME_URL) == "comeet:57.001:E7.37E"


def test_the_stored_posting_is_fenced_into_the_prompt(test_db):
    _seed(test_db)
    _job(test_db, key="comeet:57.001:E7.37E")
    assert f"<<<JOB POSTING>>>\n{POSTING}\n<<<END JOB POSTING>>>" in _prompt(FRAME_BODY)


def test_the_posting_sits_between_the_target_and_the_question(test_db):
    _seed(test_db)
    _job(test_db, key="comeet:57.001:E7.37E")
    text = _prompt(FRAME_BODY)
    assert text.index("TARGET:") < text.index("<<<JOB POSTING>>>") < text.index("QUESTION:")


def test_a_template_without_the_placeholder_sends_no_posting(test_db):
    _seed(test_db, template=OLD_TEMPLATE)
    _job(test_db, key="comeet:57.001:E7.37E")
    text = _prompt(FRAME_BODY)
    assert "JOB POSTING" not in text
    assert "{job_description}" not in text


def test_a_long_posting_is_capped_before_it_is_fenced(test_db):
    _seed(test_db)
    _job(test_db, key="comeet:57.001:E7.37E", description="We build fast systems. " * 500)
    text = _prompt(FRAME_BODY)
    body = text.split("<<<JOB POSTING>>>\n", 1)[1].split("\n<<<END JOB POSTING>>>", 1)[0]
    assert 0 < len(body) <= 6000


def test_a_form_with_no_stored_job_adds_nothing(test_db):
    _seed(test_db)
    text = _prompt(FRAME_BODY)
    assert "JOB POSTING" not in text
    assert "{job_description}" not in text


def test_a_job_is_found_by_its_url_when_it_has_no_posting_key(test_db):
    _seed(test_db)
    url = "https://careers.example.com/jobs/42"
    _job(test_db, url=url)
    text = _prompt({"question": "Why us?", "company": "Example", "position": "PM", "url": url})
    assert f"<<<JOB POSTING>>>\n{POSTING}" in text


def test_the_default_prompt_has_the_job_description_placeholder():
    assert "{job_description}" in DEFAULT_SETTINGS["autofill_prompt"][0]


def test_the_retired_posting_switch_row_is_removed_at_startup(test_db):
    test_db.add(Setting(key="autofill_include_posting", value="true"))
    test_db.commit()
    cleanup_removed_settings(test_db)
    assert test_db.query(Setting).filter(Setting.key == "autofill_include_posting").count() == 0


def test_the_form_request_gets_the_posting_end_to_end(api_client, test_db, monkeypatch):
    test_db.add(Setting(key="dashboard_api_key", value=""))
    _seed(test_db)
    _job(test_db, key="comeet:57.001:E7.37E")
    prompts = []

    async def fake(prompt, system, max_tokens=400, cached_prefix=None):
        prompts.append((cached_prefix or "") + prompt)
        return {"text": '{"answer": "Hi"}', "usage": {}}
    monkeypatch.setattr("backend.api.routes_autofill.call_autofill_llm", fake, raising=True)

    r = api_client.post("/api/autofill/answer", json=FRAME_BODY)
    assert r.status_code == 200
    assert "TARGET: Arpeely - Senior Back End Developer" in prompts[0]
    assert "<<<JOB POSTING>>>" in prompts[0]
