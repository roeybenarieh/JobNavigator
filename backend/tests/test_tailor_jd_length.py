"""Tailoring reads the first 8,000 characters of a job description, the same span the scorer reads."""
import uuid

import pytest

from backend.api import routes_resumes
from backend.models.db import Job, Resume, Setting

HEAD = "a" * 8000
TAIL = "TAILMARK"


def _base_and_settings(test_db):
    base = Resume(id=uuid.uuid4(), name="Base", is_base=True,
                  json_data={"summary": "Base summary.", "experience": [], "skills": {}})
    test_db.add_all([
        base,
        Setting(key="cv_tailor_prompt", value="Resume:\n{resume_json}\n\nJD:\n{job_description}"),
        Setting(key="tailor_auto_quick_score", value="off"),
    ])
    test_db.commit()
    return base


def _fake_llm(monkeypatch):
    captured = {}

    async def fake_call(prompt, system, max_tokens=3000):
        captured["prompt"] = prompt
        return {"text": '{"summary": "x", "experience": [], "skills": {}}', "usage": {}}

    monkeypatch.setattr("backend.analyzer.llm_client.call_cv_tailor_llm", fake_call)
    return captured


@pytest.mark.asyncio
async def test_the_prompt_carries_the_first_8000_characters_of_the_job(test_db, monkeypatch):
    base = _base_and_settings(test_db)
    job = Job(id=uuid.uuid4(), title="Engineer", company="Acme", description=HEAD + TAIL,
              external_id="ext-tailor-jd-length")
    test_db.add(job)
    test_db.commit()
    captured = _fake_llm(monkeypatch)

    await routes_resumes._tailor_impl(str(base.id), str(job.id), None)

    assert HEAD in captured["prompt"]
    assert TAIL not in captured["prompt"]


@pytest.mark.asyncio
async def test_a_pasted_description_keeps_the_same_8000_characters(test_db, monkeypatch):
    base = _base_and_settings(test_db)
    _fake_llm(monkeypatch)

    await routes_resumes._tailor_impl(str(base.id), None, HEAD + TAIL)

    copy = test_db.query(Resume).filter(Resume.is_base == False).first()  # noqa: E712
    assert copy.json_data["_tailor_context"]["job_description"] == HEAD
