"""StartupJobs source: the MCP client, paging, the city filter, detail text and the mode wiring
(no network: the MCP server is a fake transport)."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from backend.models.db import Search
from backend.scraper import search_modes as M
from backend.scraper._shared import job_boards
from backend.scraper._shared.link_kinds import _on_board
from backend.scraper.sources import startupjobs


def _search(**kw):
    base = dict(name="t", search_mode="startupjobs", search_term="", location="", is_remote=None,
                hours_old=0, results_wanted=100, sources=[], company_filter=[])
    base.update(kw)
    return SimpleNamespace(**base)


def _job(i, locality="Tel Aviv", days_old=1):
    return {"ojcp_id": f"startupjobs.co.il:{i}", "title": f"Engineer {i}",
            "employer": {"name": "Acme", "ojcp_employer_id": "startupjobs.co.il:acme"},
            "datePosted": (datetime.now(timezone.utc) - timedelta(days=days_old)).date().isoformat(),
            "url": f"https://www.startupjobs.co.il/jobs/{i}-engineer",
            "jobLocation": {"@type": "Place", "address": {"addressLocality": locality, "addressCountry": "IL"}},
            "skills_required": ["Python", "SQL"]}


class FakeMCP:
    """Answers the three calls the source makes: initialize, search_jobs and get_job_detail."""

    def __init__(self, total=0, jobs=(), detail=None):
        self.calls = []
        self.total = total
        self.jobs = list(jobs)
        self.detail = detail

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        method = body.get("method")
        if method == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 0, "result": {}},
                                  headers={"mcp-session-id": "sess-1"})
        if method == "notifications/initialized":
            return httpx.Response(202)
        assert request.headers.get("mcp-session-id") == "sess-1"
        name, args = body["params"]["name"], body["params"]["arguments"]
        self.calls.append((name, args))
        if name == "search_jobs":
            offset = args["pagination"]["offset"]
            page = self.jobs[offset:offset + args["pagination"]["limit"]]
            result = {"total_results": self.total, "returned": len(page), "jobs": page}
        else:
            result = {"job": self.detail}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                                         "result": {"structuredContent": result, "content": []}})


@pytest.fixture
def mcp(monkeypatch):
    fake = FakeMCP()
    monkeypatch.setattr(job_boards, "http_client", lambda mounts=None: httpx.AsyncClient(
        transport=httpx.MockTransport(fake), follow_redirects=True))
    return fake


@pytest.mark.asyncio
async def test_listing_pages_through_every_job(mcp):
    mcp.jobs = [_job(i) for i in range(60)]
    mcp.total = 60
    async with httpx.AsyncClient(transport=httpx.MockTransport(mcp)) as client:
        rows = await startupjobs._list(client, _search(), 100)
    assert len(rows) == 60
    assert [args["pagination"]["offset"] for name, args in mcp.calls] == [0, 50]


@pytest.mark.asyncio
async def test_city_is_sent_as_the_server_location_filter(mcp):
    mcp.jobs = [_job(1)]
    mcp.total = 1
    async with httpx.AsyncClient(transport=httpx.MockTransport(mcp)) as client:
        await startupjobs._list(client, _search(location="Tel Aviv, Israel"), 10)
    assert mcp.calls[0][1]["location"] == {"city": "Tel Aviv"}
    assert mcp.calls[0][1]["query"] == ""


@pytest.mark.asyncio
async def test_listing_stops_at_the_limit(mcp):
    mcp.jobs = [_job(i) for i in range(50)]
    mcp.total = 500
    async with httpx.AsyncClient(transport=httpx.MockTransport(mcp)) as client:
        rows = await startupjobs._list(client, _search(), 5)
    assert len(rows) == 5
    assert len(mcp.calls) == 1


def test_row_takes_the_job_city_not_the_employer_country():
    row = startupjobs._row(_job(7, locality="Warsaw"))
    assert row["location"] == "Warsaw"
    assert row["url"] == "https://www.startupjobs.co.il/jobs/7-engineer"
    assert row["company"] == "Acme"
    assert row["ref"] == "startupjobs.co.il:7"


@pytest.mark.asyncio
async def test_detail_adds_the_description_and_skills(monkeypatch):
    fake = FakeMCP(detail={"description": "<p>Build <b>things</b></p>", "skills_required": ["Go"]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        row = startupjobs._row(_job(7))
        await startupjobs._detail(client, row)
    assert fake.calls == [("get_job_detail", {"job_id": "startupjobs.co.il:7", "include_employer_context": False})]
    assert row["description"] == "Build things\nSkills: Go"


def test_old_jobs_are_dropped_when_hours_old_is_set():
    fresh = startupjobs._row(_job(1, days_old=1))
    old = startupjobs._row(_job(2, days_old=20))
    assert job_boards.too_old(fresh, 168) is None
    assert job_boards.too_old(old, 168) is not None


def test_a_job_from_yesterday_survives_a_24_hour_window():
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    row = startupjobs._row(dict(_job(3), datePosted=yesterday))
    assert job_boards.too_old(row, 24) is None


def test_startupjobs_needs_no_search_term():
    assert M.config_error(Search(search_mode="startupjobs")) is None


def test_startupjobs_links_stay_board_links():
    assert _on_board("https://www.startupjobs.co.il/jobs/4162-quantum-application-engineer")
