"""startupjobs.co.il source: open jobs at Israeli startups, read from the public MCP server that
StartupJobs Israel publishes for AI agents (no account, no key). Its `search_jobs` tool returns the
jobs ranked like the website, 50 per page at most; `get_job_detail` adds the description.

A search with no term lists every open job; City keeps the jobs in that city (the server filters
it). A job's link is its StartupJobs page, which the site credits. Applying leaves through its
redirect to the employer, so no `apply_url` is kept: the job stays a Board link.
"""
import weakref

import httpx

from backend.models.db import Search
from backend.scraper._shared import job_boards
from backend.scraper._shared.job_boards import Board, BoardError, city_of, make_row, term_of, too_old
from backend.scraper._shared.html_text import html_to_text

_MCP = "https://www.startupjobs.co.il/ojcp/mcp"
_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
_PAGE = 50            # the server's maximum page size
_MAX_PAGES = 20       # 1,000 jobs at most per run
_MAX_DETAILS = 60     # job pages read per run; the rest wait for the next run, unsaved


async def _open(client: httpx.AsyncClient) -> dict:
    """A new MCP session. Returns the headers every later call sends."""
    init = {"protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "jobnavigator", "version": "1"}}
    resp = await client.post(_MCP, headers=_HEADERS,
                             json={"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": init})
    if resp.status_code >= 400:
        raise BoardError(f"HTTP {resp.status_code} from the StartupJobs server")
    headers = dict(_HEADERS)
    if resp.headers.get("mcp-session-id"):
        headers["mcp-session-id"] = resp.headers["mcp-session-id"]
    await client.post(_MCP, headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    return headers


_SESSIONS = weakref.WeakKeyDictionary()    # one MCP session per HTTP client, a run's calls share it


async def _session(client: httpx.AsyncClient) -> dict:
    if client not in _SESSIONS:
        _SESSIONS[client] = await _open(client)
    return _SESSIONS[client]


async def _call(client: httpx.AsyncClient, headers: dict, tool: str, arguments: dict) -> dict:
    resp = await client.post(_MCP, headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})
    if resp.status_code >= 400:
        raise BoardError(f"HTTP {resp.status_code} from the StartupJobs server")
    body = resp.json()
    result = body.get("result") or {}
    if "error" in body or result.get("isError"):
        raise BoardError(f"StartupJobs {tool} failed")
    return result.get("structuredContent") or {}


def _posted(day) -> str | None:
    """The server gives a date with no time. Read as midnight, yesterday's job would look a day
    old and the 24-hour default would drop every job; the end of that day is the honest bound."""
    if isinstance(day, str) and len(day) == 10:
        return f"{day}T23:59:59+00:00"
    return day or None


def _row(j: dict) -> dict:
    # addressCountry is the employer's country, not the job's: "Warsaw" comes with "IL".
    place = ((j.get("jobLocation") or {}).get("address") or {}).get("addressLocality")
    return make_row(
        title=j.get("title"), company=(j.get("employer") or {}).get("name") or "",
        url=j.get("url") or "", location=place or "", posted=_posted(j.get("datePosted")),
        description=", ".join(j.get("skills_required") or []), ref=j.get("ojcp_id"))


async def _list(client: httpx.AsyncClient, search: Search, limit: int) -> list:
    headers = await _session(client)
    base = {"query": term_of(search)}
    city = city_of(search)
    if city:
        base["location"] = {"city": city}
    rows = []
    for page in range(_MAX_PAGES):
        result = await _call(client, headers, "search_jobs",
                             dict(base, pagination={"limit": _PAGE, "offset": page * _PAGE}))
        jobs = result.get("jobs") or []
        rows += [r for r in (_row(j) for j in jobs) if not too_old(r, search.hours_old)]
        if not jobs or len(rows) >= limit or (page + 1) * _PAGE >= (result.get("total_results") or 0):
            break
    return rows[:limit]


async def _detail(client: httpx.AsyncClient, r: dict) -> None:
    headers = await _session(client)
    job = (await _call(client, headers, "get_job_detail",
                       {"job_id": r["ref"], "include_employer_context": False})).get("job") or {}
    text = html_to_text(job.get("description") or "")
    skills = ", ".join(job.get("skills_required") or [])
    r["description"] = "\n".join(x for x in (text, f"Skills: {skills}" if skills else "") if x)


BOARDS = {"startupjobs": Board("StartupJobs", _list, detail=_detail, max_details=_MAX_DETAILS)}


async def run(search: Search) -> dict:
    return await job_boards.run(search, BOARDS)


async def preview(search: Search, db) -> dict:
    return await job_boards.preview(search, db, BOARDS)
