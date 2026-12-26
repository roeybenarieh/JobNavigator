"""A template or error shell is never a posting. The page cache, the description fetch, résumé tailoring and
the prep handover all refuse it, and the prep handover and tailoring take the posting from the same role."""
from unittest.mock import MagicMock

import pytest

SPARK_SHELL = (
    "Spark Hire Recruit Jobs | Spark Hire Recruit - Collaborative Recruiting An error occured. "
    "Please try again {{company.name}} Thanks for your interest in {{company.name}}. "
    "We're sorry, but there are currently no open positions. {{ position.name }} "
    "{{ position.department }} {{position.location.displayName || position.location.name }} {{field.name}}"
)
REAL_POSTING = "<html><body><h1>Senior Infrastructure Developer</h1><p>Build the storage control plane.</p></body></html>"


def test_a_spark_hire_shell_is_a_placeholder():
    from backend.scraper._shared.bot_wall import is_placeholder_page
    assert is_placeholder_page(SPARK_SHELL)
    assert is_placeholder_page("<h1>{{company.name}}</h1><p>{{ position.name }}</p><p>{{field.name}}</p>")


def test_the_error_screen_is_a_placeholder():
    from backend.scraper._shared.bot_wall import is_placeholder_page
    assert is_placeholder_page("<p>An error occured. Please try again</p>")


def test_a_real_posting_is_not_a_placeholder():
    from backend.scraper._shared.bot_wall import is_placeholder_page
    assert not is_placeholder_page(REAL_POSTING)
    assert not is_placeholder_page("")
    assert not is_placeholder_page(None)


def test_one_template_looking_expression_in_a_posting_is_not_a_placeholder():
    from backend.scraper._shared.bot_wall import is_placeholder_page
    assert not is_placeholder_page("You will write {{ templates }} for our customers.")


@pytest.mark.asyncio
async def test_the_description_fetch_refuses_a_generic_page_that_is_a_shell(monkeypatch):
    import backend.scraper._shared.url_safety as safety
    from backend.scraper.ats import _descriptions

    async def public(url):
        return None

    async def no_ats(url, job=None):
        return None

    shell = MagicMock(text=SPARK_SHELL, status_code=200)
    shell.raise_for_status = MagicMock()

    async def fake_get(url, **kw):
        return shell

    monkeypatch.setattr(safety, "assert_public_http_url_async", public)
    monkeypatch.setattr(safety, "safe_get", fake_get)
    monkeypatch.setattr(_descriptions, "_fetch_description_ats", no_ats)
    assert await _descriptions._fetch_job_description("https://careers.example.com/jobs/42") is None


@pytest.mark.asyncio
async def test_a_posting_with_a_client_side_template_in_its_script_is_still_read(monkeypatch):
    import backend.scraper._shared.url_safety as safety
    from backend.scraper.ats import _descriptions

    async def public(url):
        return None

    async def no_ats(url, job=None):
        return None

    page = ("<html><head><script type='text/x-handlebars'>{{#each jobs}}{{name}} {{location}} {{team}}{{/each}}"
            "</script></head><body><h1>Senior Engineer</h1><p>"
            + "Build the storage control plane for AI workloads across every rack. " * 3 + "</p></body></html>")
    resp = MagicMock(text=page, status_code=200)
    resp.raise_for_status = MagicMock()

    async def fake_get(url, **kw):
        return resp

    monkeypatch.setattr(safety, "assert_public_http_url_async", public)
    monkeypatch.setattr(safety, "safe_get", fake_get)
    monkeypatch.setattr(_descriptions, "_fetch_description_ats", no_ats)
    text = await _descriptions._fetch_job_description("https://careers.example.com/jobs/43")
    assert "Build the storage control plane for AI workloads" in text
    assert "{{" not in text


@pytest.mark.asyncio
async def test_the_page_cache_does_not_store_a_shell(monkeypatch, test_db):
    from sqlalchemy.orm import sessionmaker
    import backend.scraper._shared.url_safety as safety
    from backend.models.db import Job
    from backend.api import routes_applications

    job = Job(external_id="shell-1", content_hash="shell1", company="Acme", title="Senior PM",
              url="https://careers.example.com/jobs/42")
    test_db.add(job)
    test_db.commit()
    monkeypatch.setattr(routes_applications, "SessionLocal", sessionmaker(bind=test_db.get_bind()), raising=False)

    async def public(url):
        return None

    shell = MagicMock(text=SPARK_SHELL, status_code=200)
    shell.raise_for_status = MagicMock()

    async def fake_get(url, **kw):
        return shell

    async def no_browser(url):
        return ""

    monkeypatch.setattr(safety, "assert_public_http_url_async", public)
    monkeypatch.setattr(safety, "safe_get", fake_get)
    monkeypatch.setattr(routes_applications, "_fetch_with_playwright", no_browser)
    await routes_applications._cache_job_page(str(job.id), job.url)

    test_db.expire_all()
    back = test_db.query(Job).filter(Job.id == job.id).first()
    assert back.cached_page_text is None
    assert back.cache_error and "placeholder" in back.cache_error


@pytest.mark.asyncio
async def test_tailoring_does_not_use_a_shell_as_the_job_description(test_db):
    from backend.api.routes_resumes import _resolve_tailoring_jd
    from backend.tests.r4_support import make_job

    job = make_job(test_db, company="Comeet", title="Senior Infrastructure Developer", url="",
                   description=SPARK_SHELL)
    job.cached_page_text = SPARK_SHELL
    test_db.commit()
    assert await _resolve_tailoring_jd(job, db=test_db) == ""


@pytest.mark.asyncio
async def test_tailoring_falls_back_to_the_cached_page_when_the_description_is_a_shell(test_db):
    from backend.api.routes_resumes import _resolve_tailoring_jd
    from backend.tests.r4_support import make_job

    job = make_job(test_db, company="Comeet", title="Senior Infrastructure Developer", url="",
                   description=SPARK_SHELL)
    job.cached_page_text = REAL_POSTING
    test_db.commit()
    assert await _resolve_tailoring_jd(job, db=test_db) == REAL_POSTING
