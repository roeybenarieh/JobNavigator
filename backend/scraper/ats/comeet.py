"""Comeet ATS handler: the board page comeet.com/jobs/<slug>/<uid> ships a public read token
that unlocks the whole board from the Careers API on comeet.co, one request for every position.
Matched on `comeet.com/jobs/` so job links from the board work too."""
import logging
import re
from urllib.parse import urlsplit

import httpx

from backend.scraper._shared.filters import _validate_job
from backend.scraper._shared.html_text import html_to_text
from backend.scraper._shared.urls import host_matches
from backend.scraper._shared.errors import raise_if_board_gone

logger = logging.getLogger("jobnavigator.scraper.ats.comeet")

_BOARD_RE = re.compile(r"^/jobs/([\w.-]+)/([\w.-]+)(?:/|$)", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(r"couldn.t find your dream job", re.IGNORECASE)
_ARRANGEMENT = {"remote": "remote", "hybrid": "hybrid", "on_site": "onsite", "on-site": "onsite", "onsite": "onsite"}


def _country_names() -> dict:
    from backend.analyzer.location import COUNTRY_NAMES
    names = {}
    for name, code in COUNTRY_NAMES.items():
        names.setdefault(code, name.title())
    return names


def is_comeet(url: str) -> bool:
    """Check the host and path, not text embedded in an unrelated URL."""
    try:
        parsed = urlsplit(url)
        return (parsed.scheme.lower() in ("http", "https")
                and host_matches(url, "comeet.com")
                and bool(_BOARD_RE.match(parsed.path)))
    except (TypeError, ValueError):
        return False


def _token_pattern(uid: str):
    return re.compile(r'"company_uid":\s*"' + re.escape(uid) + r'"[^"]*"token":\s*"([^"]+)"')


def _location(loc: dict) -> str | None:
    city = (loc.get("city") or "").strip()
    country = (loc.get("country") or "").strip()
    if city or country:
        return ", ".join(x for x in (city, _country_names().get(country, country)) if x)
    name = (loc.get("name") or "").strip()
    return None if name.upper() == "HQ" else (name or None)


async def scrape(url: str, debug: bool = False) -> list[dict] | tuple:
    """Fetch every position of a Comeet board. The token comes from the board page; the
    structured city and country are read instead of the free-text location label, which
    Comeet often sets to "HQ"."""
    match = _BOARD_RE.match(urlsplit(url).path) if is_comeet(url) else None
    if not match:
        if debug:
            return [], [{"title": "(none)", "url": url, "selector": "comeet_api", "reason": "No slug and uid in URL"}]
        return []
    slug, uid = match.group(1), match.group(2)
    board_url = f"https://www.comeet.com/jobs/{slug}/{uid}"

    jobs = []
    rejected = []

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        page = await client.get(board_url)
        if page.status_code != 200:
            logger.warning(f"Comeet board returned {page.status_code} for {slug}/{uid}")
            if not debug:
                raise_if_board_gone(page.status_code, "Comeet", slug)
            if debug:
                return [], [{"title": "(none)", "url": board_url, "selector": "comeet_board", "reason": f"HTTP {page.status_code}"}]
            raise RuntimeError(f"Comeet board '{slug}': HTTP {page.status_code}")

        token_match = _token_pattern(uid).search(page.text)
        if not token_match:
            reason = "Comeet token not found on the board page"
            logger.warning(f"{reason} for {slug}/{uid}")
            if debug:
                return [], [{"title": "(none)", "url": board_url, "selector": "comeet_board", "reason": reason}]
            raise RuntimeError(f"Comeet board '{slug}': {reason}")

        resp = await client.get(
            f"https://www.comeet.co/careers-api/2.0/company/{uid}/positions",
            params={"token": token_match.group(1), "details": "true"},
        )
        if resp.status_code != 200:
            logger.warning(f"Comeet API returned {resp.status_code} for {slug}")
            if not debug:
                raise_if_board_gone(resp.status_code, "Comeet", slug)
            if debug:
                return [], [{"title": "(none)", "url": board_url, "selector": "comeet_api", "reason": f"HTTP {resp.status_code}"}]
            raise RuntimeError(f"Comeet API for '{slug}': HTTP {resp.status_code}")

        for p in resp.json():
            title = (p.get("name") or "").strip()
            job_url = p.get("url_active_page") or p.get("url_comeet_hosted_page") or ""
            if _PLACEHOLDER_RE.search(title):
                continue
            reason = _validate_job(title, job_url)
            if reason is None:
                loc = p.get("location") or {}
                location = _location(loc)
                details = [html_to_text(item.get("value") or "") for item in (p.get("details") or [])
                           if isinstance(item, dict) and item.get("name", "").lower() in ("description", "requirements")]
                jobs.append({"title": title, "url": job_url,
                             "location": location,
                             "locations": [location] if location else [],
                             "description": "\n\n".join(text for text in details if text)[:30_000] or None,
                             "arrangement": _ARRANGEMENT.get((p.get("workplace_type") or "").lower())})
            elif debug:
                rejected.append({"title": title, "url": job_url, "selector": "comeet_api", "reason": reason})

    logger.info(f"Comeet API: fetched {len(jobs)} jobs for {slug}")
    if debug:
        return jobs, rejected
    return jobs


class ComeetPositionError(RuntimeError):
    """The Careers API did not return this posting. The page behind the link is a shell the browser fills
    in, so the API's answer is final: that page is never read in its place."""


async def fetch_position_html(url: str) -> str:
    """One position's description and requirements as an HTML document: the token from the board page, the
    text from the Careers API for that position. Raises ComeetPositionError when it does not return one."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    if len(parts) < 5 or parts[0].lower() != "jobs":
        raise ComeetPositionError("the link names no position")
    slug, uid, position = parts[1], parts[2], parts[4]

    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        page = await client.get(f"https://www.comeet.com/jobs/{slug}/{uid}")
        token_match = _token_pattern(uid).search(page.text) if page.status_code == 200 else None
        if not token_match:
            raise ComeetPositionError(f"no token on the board page (HTTP {page.status_code})")
        resp = await client.get(
            f"https://www.comeet.co/careers-api/2.0/company/{uid}/positions/{position}",
            params={"token": token_match.group(1), "details": "true"},
        )
        if resp.status_code != 200:
            raise ComeetPositionError(f"position HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError:
            raise ComeetPositionError("position is not JSON")
    if not isinstance(body, dict):
        raise ComeetPositionError("position is not an object")

    # The employer's own page carries the body only: no position title, no section labels. Stored the same
    # way, the text matches a copy of the posting word for word (same_role.same_text).
    sections = [item.get("value") for item in (body.get("details") or [])
                if isinstance(item, dict) and str(item.get("name") or "").lower() in ("description", "requirements")
                and item.get("value")]
    if not sections:
        raise ComeetPositionError("the position has no description")
    return "<html><body>" + "".join(sections) + "</body></html>"
