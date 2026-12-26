"""Goozali's public website, read with the owner's permission."""
import asyncio
import calendar
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import wraps
from ipaddress import ip_address
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import UUID

from bs4 import BeautifulSoup

from backend.analyzer.work_arrangement import ONSITE, REMOTE, from_structured
from backend.models.db import ScrapeLog, SessionLocal, get_existing_external_ids
from backend.scraper._shared import job_boards
from backend.scraper._shared.browser import _close_page, _get_browser, _new_page
from backend.scraper._shared.filters import build_search_exclude_sets, search_title_filters
from backend.scraper._shared.html_text import html_to_text
from backend.scraper._shared.dedup import make_external_id
from backend.scraper._shared.job_boards import Board, BoardError, make_row

BASE = "https://goozali.com"
UTC = timezone.utc


class GoozaliError(BoardError):
    """A source failure that can safely be shown in the run history."""


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _three_months_before(now):
    month = now.year * 12 + now.month - 1 - 3
    year, zero_based_month = divmod(month, 12)
    month = zero_based_month + 1
    day = min(now.day, calendar.monthrange(year, month)[1])
    return now.replace(year=year, month=month, day=day)


def _window_start(now, previous):
    oldest = _three_months_before(now)
    if previous is None:
        return oldest
    if previous.tzinfo is None:
        previous = previous.replace(tzinfo=UTC)
    return max(oldest, min(now, previous.astimezone(UTC)))


def _map_rows(data, search, since, now):
    if not isinstance(data, dict) or not isinstance(data.get("markers"), list):
        raise GoozaliError("Goozali returned an unrecognized map response")
    if any(not isinstance(marker, dict) or not isinstance(marker.get("jobs"), list)
           for marker in data["markers"]):
        raise GoozaliError("Goozali returned an incomplete map response")
    stats = {"undated": 0, "estimated": 0, "missing_geo": int(data.get("missingGeoCount") or 0)}
    term = (getattr(search, "search_term", None) or "").strip().casefold()
    # Several cities are separated by ";" ("," already separates a city from its country).
    places = (getattr(search, "location", None) or "").split(";")
    cities = [city for city in (p.split(",")[0].strip().casefold() for p in places) if city]
    oldest = _three_months_before(now)
    out, seen = [], set()
    for marker in data["markers"]:
        for item in marker["jobs"]:
            if not isinstance(item, dict):
                raise GoozaliError("Goozali returned an invalid job in the map")
            try:
                identifier = str(UUID(str(item.get("id") or "")))
            except ValueError:
                raise GoozaliError("Goozali returned a job without a valid identifier") from None
            if identifier in seen:
                continue
            seen.add(identifier)
            created = _date(item.get("createdAt"))
            if created is None:
                stats["undated"] += 1
                continue
            if not since <= created <= now:
                continue
            # Only a date the source reported ("published") is a posting date. Anything else is
            # Goozali's estimate, so such a job is placed by when Goozali first saw it.
            posted = _date(item.get("postedAt")) if item.get("postedAtKind") == "published" else None
            if posted is not None and posted < oldest:
                continue
            estimated = posted is None
            title = item.get("jobTitle") or ""
            company = item.get("companyName") or ""
            location = item.get("location") or ""
            text = " ".join([str(title), str(item.get("role") or ""),
                             " ".join(str(x) for x in (item.get("techStack") or []))]).casefold()
            if term and not all(word in text for word in term.split()):
                continue
            arrangement = from_structured(item.get("workMode"))
            remote_filter = getattr(search, "is_remote", None)
            if remote_filter is True and arrangement != REMOTE:
                continue
            if remote_filter is False and arrangement != ONSITE:
                continue
            # A location of just "Israel", with or without "(Hybrid)", names no city to filter on.
            countrywide = str(location).split("(")[0].strip().casefold() == "israel"
            if (cities and arrangement != REMOTE and not countrywide
                    and not any(city in str(location).casefold() for city in cities)):
                continue
            if not title or not company or item.get("jobStatus") not in ("active", "unconfirmed"):
                continue
            stats["estimated"] += estimated
            out.append(make_row(
                title=title, company=company, location=location,
                url=f"{BASE}/jobs/{identifier}", posted=None if estimated else posted.isoformat(),
                arrangement=arrangement, ref=identifier, first_seen=created.isoformat(),
                date_estimated=estimated,
            ))
    out.sort(key=lambda row: (row["first_seen"], row["ref"]))
    stats["map_jobs"] = len(seen)
    total = data.get("totalMatching")
    stats["capped"] = bool(data.get("capped")) or (
        isinstance(total, int) and total > stats["map_jobs"] + stats["missing_geo"]
    )
    return out, stats


def _map_watermark(now, headers):
    try:
        age = max(0, int(headers.get("age", "0")))
    except (TypeError, ValueError):
        age = 0
    watermark = now - timedelta(seconds=age + 120)
    try:
        date = parsedate_to_datetime(headers.get("date", ""))
        if date.tzinfo is not None:
            watermark = min(watermark, date.astimezone(UTC))
    except (TypeError, ValueError):
        pass
    return watermark


def _parse_detail(html):
    soup = BeautifulSoup(html, "html.parser")
    description = soup.find(attrs={"data-job-markdown": True})
    apply_url = None
    for link in soup.find_all("a", href=True):
        if link.get_text(" ", strip=True).casefold() not in ("apply", "הגשה"):
            continue
        url = link["href"]
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if (parsed.scheme != "https" or not host or parsed.username or parsed.password
                or host in ("goozali.com", "localhost")
                or host.endswith((".goozali.com", ".localhost", ".local"))):
            continue
        try:
            if not ip_address(host).is_global:
                continue
        except ValueError:
            pass  # a DNS hostname, not an IP address
        apply_url = url
        break
    heading = soup.find("h1")
    return {"description": html_to_text(str(description)) if description else "",
            "apply_url": apply_url,
            "title": heading.get_text(" ", strip=True) if heading else ""}


def _last_watermark(db, search_id):
    logs = (db.query(ScrapeLog)
            .filter(ScrapeLog.search_id == search_id, ScrapeLog.source == "goozali",
                    ScrapeLog.error.is_(None))
            .order_by(ScrapeLog.ran_at.desc()).all())
    for log in logs:
        entry = (log.source_breakdown or {}).get("goozali") or {}
        stamp = _date(entry.get("completed_through"))
        if stamp is not None:
            return stamp
    return None


def _completed_watermark(state, result, existing_ids):
    if (not state.get("loaded") or result.get("error")
            or state.get("stats", {}).get("capped")
            or state.get("candidate_ids", set()) - existing_ids):
        return None
    return state.get("watermark")


def _select_candidates(rows, existing_ids, limit, rejection):
    candidates = []
    identifiers = set()
    for row in rows:
        external_id = make_external_id(row["company"], row["title"], row["url"])
        if external_id in existing_ids or external_id in identifiers or rejection(row):
            continue
        identifiers.add(external_id)
        candidates.append(row)
    return candidates[:limit], identifiers


async def _read_website_map(page):
    """Read the map response the public website requests during its normal page load."""
    future = asyncio.get_running_loop().create_future()

    def on_response(response):
        url = urlparse(response.url)
        if (url.scheme == "https" and url.hostname in ("goozali.com", "www.goozali.com")
                and url.path == "/api/jobs/map" and not future.done()):
            future.set_result(response)

    page.on("response", on_response)
    try:
        response = await page.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
        if response is None:
            raise GoozaliError("Goozali returned no page response")
        url = urlparse(response.url)
        if url.scheme != "https" or url.hostname not in ("goozali.com", "www.goozali.com"):
            raise GoozaliError("Goozali redirected outside its website")
        if response.status != 200:
            raise GoozaliError(f"Goozali page returned HTTP {response.status}")
        try:
            map_response = await asyncio.wait_for(future, timeout=30)
        except asyncio.TimeoutError:
            raise GoozaliError("Goozali did not load its job map") from None
        if map_response.status != 200:
            raise GoozaliError(f"Goozali job map returned HTTP {map_response.status}")
        try:
            data = await asyncio.wait_for(map_response.json(), timeout=45)
        except (ValueError, asyncio.TimeoutError):
            raise GoozaliError("Goozali returned unreadable job map data") from None
        return data, map_response.headers
    finally:
        page.remove_listener("response", on_response)
        if not future.done():
            future.cancel()


def _now():
    return datetime.now(UTC)


_SITE_LOCK = asyncio.Lock()


def _one_site_at_a_time(function):
    @wraps(function)
    async def wrapped(*args, **kwargs):
        async with _SITE_LOCK:
            return await function(*args, **kwargs)
    return wrapped


class _Website:
    """One browser and one chronological, account-scoped scan per run."""

    def __init__(self, search, preview=False):
        self.search = search
        self.preview = preview
        self.state = {"loaded": False, "candidate_ids": set(), "stats": {}}
        self.pw = self.browser = self.page = None
        self.lock = asyncio.Lock()
        self.blocked = None
        self.last_request = 0.0
        self.boards = {"goozali": Board("Goozali", self.list, detail=self.detail,
                                        max_details=50, ignore_hours_old=True)}

    async def fetch_map(self):
        self.pw, self.browser = await _get_browser()
        self.page = await _new_page(self.browser)
        result = await _read_website_map(self.page)
        self.last_request = time.monotonic()
        return result

    async def list(self, client, search, limit):
        now = _now()
        db = SessionLocal()
        try:
            previous = _last_watermark(db, search.id)
            existing = set() if self.preview else get_existing_external_ids(db)
            include, exclude = search_title_filters(search, db)
            global_ex, search_ex = build_search_exclude_sets(db, search)
        finally:
            db.close()
        data, headers = await self.fetch_map()
        rows, stats = _map_rows(data, search, _window_start(now, previous), now)
        for row in rows:
            row["source"] = "goozali"
        def rejection(row):
            return job_boards._rejection(row, search, self.boards, include, exclude, global_ex, search_ex)
        selected, ids = _select_candidates(rows, existing, limit, rejection)
        self.state.update(loaded=True, candidate_ids=ids, stats=stats,
                          watermark=_map_watermark(now, headers))
        return selected

    async def detail(self, client, row):
        async with self.lock:
            if self.blocked:
                raise GoozaliError(self.blocked)
            delay = 1.0 - (time.monotonic() - self.last_request)
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                response = await self.page.goto(row["url"], wait_until="load", timeout=45000)
                self.last_request = time.monotonic()
                if response is None:
                    raise GoozaliError("Goozali returned no job page response")
                url = urlparse(response.url)
                if url.scheme != "https" or url.hostname not in ("goozali.com", "www.goozali.com"):
                    raise GoozaliError("Goozali redirected a job page outside its website")
                if response.status != 200:
                    raise GoozaliError(f"Goozali job page returned HTTP {response.status}")
                detail = _parse_detail(await self.page.content())
                if row["title"].casefold() not in detail["title"].casefold():
                    raise GoozaliError("Goozali returned an unrecognized job page")
                row["description"] = detail["description"]
                row["apply_url"] = job_boards.employer_apply(detail["apply_url"])
            except Exception as exc:
                self.blocked = str(exc) if isinstance(exc, GoozaliError) else "Goozali job page failed"
                raise GoozaliError(self.blocked) from None

    async def close(self):
        try:
            if self.page:
                await _close_page(self.page)
        finally:
            try:
                if self.browser:
                    await self.browser.close()
            finally:
                if self.pw:
                    await self.pw.stop()


@_one_site_at_a_time
async def run(search):
    site = _Website(search)
    try:
        result = await job_boards.run(search, site.boards)
        entry = (result.get("source_breakdown") or {}).get("goozali")
        if entry is not None and site.state["loaded"]:
            if site.blocked:
                entry["error"] = site.blocked
                result["error"] = site.blocked
            db = SessionLocal()
            try:
                existing = get_existing_external_ids(db)
            finally:
                db.close()
            stats = site.state["stats"]
            entry.update(stats)
            entry["returned"] = stats["map_jobs"]
            entry["incremental"] = True
            entry["pending"] = len(site.state["candidate_ids"] - existing)
            stamp = _completed_watermark(site.state, result, existing)
            if stamp is not None:
                entry["completed_through"] = stamp.isoformat()
        return result
    finally:
        await site.close()


@_one_site_at_a_time
async def preview(search, db):
    site = _Website(search, preview=True)
    try:
        result = await job_boards.preview(search, db, site.boards)
        if site.blocked:
            result.setdefault("source_errors", {})["goozali"] = site.blocked
        if site.state["loaded"]:
            stats = site.state["stats"]
            result["preview_note"] = (f"Goozali map omits {stats['missing_geo']} unmapped jobs; "
                                      f"{stats['estimated']} jobs have an estimated posting date (placed by "
                                      f"when Goozali first saw them); {stats['undated']} with no first-seen "
                                      f"date were skipped.")
        return result
    finally:
        await site.close()


@_one_site_at_a_time
async def check_connection():
    """Check the public map without creating a search or saving any jobs."""
    site = _Website(None, preview=True)
    try:
        data, _ = await site.fetch_map()
        now = _now()
        _, stats = _map_rows(data, SimpleNamespace(search_term="", location="", is_remote=None),
                             _three_months_before(now), now)
        return {"ok": True, "mapped_jobs": stats["map_jobs"], "unmapped_jobs": stats["missing_geo"],
                "incomplete": stats["capped"]}
    finally:
        await site.close()
