"""Tests for ats/comeet.py — detection, token lookup and Careers API parsing."""
from unittest.mock import AsyncMock, MagicMock

import pytest

BOARD = "https://www.comeet.com/jobs/acme/76.005"
PAGE_HTML = '<script>var board = {"company_uid": "76.005", "token": "TOKEN123"};</script>'
POSITIONS = [
    {
        "uid": "A1.001",
        "name": "Backend Developer",
        "location": {"name": "HQ", "city": "Petah Tikva", "country": "IL"},
        "workplace_type": "on_site",
        "url_active_page": "https://www.comeet.com/jobs/acme/76.005/backend-developer/A1.001",
    },
    {
        "uid": "A1.002",
        "name": "Product Manager",
        "location": {"name": "HQ", "city": "", "country": ""},
        "workplace_type": "hybrid",
        "url_active_page": "https://www.comeet.com/jobs/acme/76.005/product-manager/A1.002",
    },
]


def _resp(status, text="", body=None):
    resp = MagicMock()
    resp.status_code = status
    resp.text = text
    resp.json = MagicMock(return_value=body)
    return resp


def _client(monkeypatch, responses):
    client = MagicMock()
    client.get = AsyncMock(side_effect=responses)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("httpx.AsyncClient", lambda **kw: client)
    return client


def test_is_comeet_detects_board_and_job_links():
    from backend.scraper.ats.comeet import is_comeet
    assert is_comeet(BOARD)
    assert is_comeet("https://www.comeet.com/jobs/acme/76.005/backend-developer/A1.001")


def test_is_comeet_rejects_other_hosts():
    from backend.scraper.ats.comeet import is_comeet
    assert not is_comeet("https://boards.greenhouse.io/acme")
    assert not is_comeet("https://attacker.com/?url=comeet.com/jobs/")


@pytest.mark.asyncio
async def test_scrape_comeet_reads_token_and_positions(monkeypatch):
    client = _client(monkeypatch, [
        _resp(200, text=PAGE_HTML),
        _resp(200, body=POSITIONS),
    ])

    from backend.scraper.ats.comeet import scrape
    jobs = await scrape(BOARD)

    api_call = client.get.await_args_list[1]
    assert api_call.args[0] == "https://www.comeet.co/careers-api/2.0/company/76.005/positions"
    assert api_call.kwargs["params"] == {"token": "TOKEN123", "details": "true"}
    assert [j["title"] for j in jobs] == ["Backend Developer", "Product Manager"]
    assert jobs[0]["location"] == "Petah Tikva, Israel"
    assert jobs[0]["arrangement"] == "onsite"
    assert jobs[1]["location"] is None
    assert jobs[1]["arrangement"] == "hybrid"


@pytest.mark.asyncio
async def test_scrape_comeet_skips_placeholder_and_spells_country(monkeypatch):
    positions = [
        {"name": "Couldn't find your dream job listed?", "location": {}, "workplace_type": None,
         "url_active_page": "https://www.comeet.com/jobs/acme/76.005/x/AF.02C"},
        {"name": "Digital Design Engineer",
         "location": {"name": "HQ", "city": "Sophia Antipolis", "country": "FR"},
         "workplace_type": "hybrid",
         "url_active_page": "https://www.comeet.com/jobs/acme/76.005/y/38.360"},
    ]
    _client(monkeypatch, [_resp(200, text=PAGE_HTML), _resp(200, body=positions)])

    from backend.scraper.ats.comeet import scrape
    jobs = await scrape(BOARD)
    assert [j["title"] for j in jobs] == ["Digital Design Engineer"]
    assert jobs[0]["location"] == "Sophia Antipolis, France"


@pytest.mark.asyncio
async def test_scrape_comeet_raises_when_token_missing(monkeypatch):
    _client(monkeypatch, [_resp(200, text="<html>no board here</html>")])

    from backend.scraper.ats.comeet import scrape
    with pytest.raises(RuntimeError, match="token not found"):
        await scrape(BOARD)


@pytest.mark.asyncio
async def test_scrape_comeet_board_gone_raises(monkeypatch):
    _client(monkeypatch, [_resp(404, text="not found")])

    from backend.scraper._shared.errors import BoardNotFoundError
    from backend.scraper.ats.comeet import scrape
    with pytest.raises(BoardNotFoundError):
        await scrape(BOARD)


@pytest.mark.asyncio
async def test_scrape_comeet_debug_returns_rejections(monkeypatch):
    _client(monkeypatch, [_resp(200, text=PAGE_HTML), _resp(200, body=POSITIONS)])

    from backend.scraper.ats.comeet import scrape
    jobs, rejected = await scrape(BOARD, debug=True)
    assert len(jobs) == 2
    assert rejected == []


def test_is_comeet_requires_real_board_host_and_path():
    from backend.scraper.ats.comeet import is_comeet
    assert not is_comeet('https://evil.example/comeet.com/jobs/acme/76.005')
    assert not is_comeet('https://evil.example/?next=https://comeet.com/jobs/acme/76.005')
    assert not is_comeet('https://comeet.com.evil.example/jobs/acme/76.005')
    assert not is_comeet('https://www.comeet.com/jobs/acme')
    assert is_comeet('https://www.comeet.com/jobs/acme/76.005?location=Israel')


@pytest.mark.asyncio
async def test_scrape_comeet_supplies_description_and_actual_onsite_value(monkeypatch):
    position = {**POSITIONS[0], 'workplace_type': 'On-site', 'details': [
        {'name': 'Description', 'value': '<p>Build backend services.</p>'},
        {'name': 'Requirements', 'value': '<p>Python experience.</p>'},
    ]}
    _client(monkeypatch, [_resp(200, text=PAGE_HTML), _resp(200, body=[position])])
    from backend.scraper.ats.comeet import scrape
    job = (await scrape(BOARD))[0]
    assert job['arrangement'] == 'onsite'
    assert 'Build backend services.' in job['description']
    assert 'Python experience.' in job['description']


@pytest.mark.asyncio
async def test_scrape_comeet_surfaces_api_failure(monkeypatch):
    _client(monkeypatch, [_resp(200, text=PAGE_HTML), _resp(503)])
    from backend.scraper.ats.comeet import scrape
    with pytest.raises(RuntimeError, match='HTTP 503'):
        await scrape(BOARD)
