"""Goozali's public website, read with the owner's permission."""
import asyncio
import base64
import calendar
import struct
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import wraps
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import UUID

from bs4 import BeautifulSoup

from backend.analyzer.work_arrangement import ONSITE, REMOTE, from_structured
from backend.models.db import Job, ScrapeLog, SessionLocal, get_existing_external_ids
from backend.scraper._shared import job_boards
from backend.scraper._shared.browser import _close_page, _get_browser, _new_page
from backend.scraper._shared.filters import build_search_exclude_sets, search_title_filters
from backend.scraper._shared.html_text import html_to_text
from backend.scraper._shared.dedup import make_external_id
from backend.scraper._shared.job_boards import Board, BoardError, make_row
from backend.scraper._shared.link_kinds import classify
from backend.scraper._shared.posting_links import key_of
from backend.scraper._shared.postings import is_short_link, posting_key, resolve_short_link, unwrap
from backend.scraper._shared.still_open import MANUAL_REASON, OPEN, _fetch, check_link
from backend.scraper._shared.url_safety import _literal_ip

BASE = "https://goozali.com"
LISTING_HOSTS = {"goozali.com", "www.goozali.com", "jobs.goozali.com"}
LINK_BACKFILL_LIMIT = 10
SLIM_ROWS_PER_REQUEST = 50  # the public list hydrates at most 50 codes per request
SLIM_SCAN_LIMIT = 500
UTC = timezone.utc
APPLY_LABELS = {"apply", "apply now", "apply for this job", "apply for this position",
                "apply on company site", "הגשה", "להגשה", "הגשת מועמדות"}
GONE_PAGE_TITLES = {"job not found", "page not found", "המשרה לא נמצאה", "הדף לא נמצא"}


class GoozaliError(BoardError):
    """A source failure that can safely be shown in the run history."""


class ListingGone(GoozaliError):
    """A single listing has expired; the rest of the site can still be read."""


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


def _slim_codes(data):
    """Validate the version-1 snapshot and read its little-endian job codes."""
    try:
        if data["slim"] != 1 or not isinstance(data["about"], dict):
            raise ValueError
        jobs = data["jobs"]
        count = jobs["n"]
        if (type(count) is not int or not 0 <= count <= 100_000
                or not isinstance(data["pins"], list) or not isinstance(data["companies"], list)):
            raise ValueError
        columns = {key: base64.b64decode(jobs[key], validate=True)
                   for key in ("code", "pin", "company", "bits")}
        for key, width in (("code", 4), ("pin", 2), ("company", 2), ("bits", 1)):
            if len(columns[key]) != count * width:
                raise ValueError
        for key, table in (("pin", "pins"), ("company", "companies")):
            if any(index >= len(data[table]) for (index,) in struct.iter_unpack("<H", columns[key])):
                raise ValueError
    except (KeyError, TypeError, ValueError):
        raise GoozaliError("Goozali returned an invalid or unsupported compact map") from None
    return list(dict.fromkeys(code for (code,) in struct.iter_unpack("<I", columns["code"])))


def _slim_job_code(identifier):
    """Goozali's unsigned 32-bit row code for a canonical listing UUID."""
    mask = 0xFFFFFFFF
    code = 0x811C9DC5
    for character in identifier:
        code = ((code ^ ord(character)) * 0x1000193) & mask
    code = ((code ^ (code >> 15)) * 0x2C1B3C6D) & mask
    code = ((code ^ (code >> 12)) * 0x297A2D39) & mask
    return code ^ (code >> 15)


def _map_application_link(item):
    return _application_link(item.get("applyUrl")) or _application_link(item.get("positionLink"))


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
                date_estimated=estimated, apply_url=_map_application_link(item),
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


def _application_link(value):
    if not isinstance(value, str):
        return None
    try:
        url = unwrap(value.strip())
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        if (parsed.scheme != "https" or "." not in host or parsed.username is not None
                or parsed.port not in (None, 443) or host.endswith((".localhost", ".local"))
                or _literal_ip(host) is not None or "\\" in url or any(c.isspace() for c in url)):
            return None
    except ValueError:
        return None
    return job_boards.employer_apply(url)


async def _direct_application_link(url):
    url = _application_link(url)
    if url and is_short_link(url):
        url = _application_link(await resolve_short_link(url))
        if url and is_short_link(url):
            return None
    return url


def _parse_detail(html):
    soup = BeautifulSoup(html, "html.parser")
    # The localized error page can answer 200 for an expired listing.
    if soup.title:
        page_title = soup.title.get_text(strip=True).split("|", 1)[0].strip().casefold()
        if page_title in GONE_PAGE_TITLES:
            raise ListingGone("Goozali no longer lists this job")
    description = soup.find(attrs={"data-job-markdown": True})
    apply_url = None
    for link in soup.find_all("a", href=True):
        if link.find_parent(attrs={"data-job-markdown": True}) is not None:
            continue
        if any(" ".join(label.split()).casefold() in APPLY_LABELS
               for label in (link.get_text(" ", strip=True), link.get("aria-label", ""))):
            apply_url = _application_link(link["href"])
            if apply_url:
                break
    heading = soup.find("h1")
    return {"description": html_to_text(str(description)) if description else "",
            "apply_url": apply_url,
            "title": heading.get_text(" ", strip=True) if heading else ""}


def _listing_id(url):
    try:
        parsed = urlparse(url or "")
        parts = parsed.path.strip("/").split("/")
        if (parsed.scheme == "https" and parsed.netloc in LISTING_HOSTS
                and len(parts) >= 2 and parts[-2] == "jobs"):
            return str(UUID(parts[-1]))
    except ValueError:
        pass
    return None


def _link_backfill_batch():
    """Resume the account's scan of saved listings independently of the import watermark."""
    with SessionLocal() as db:
        cursor = ScrapeLog.source_breakdown["goozali"]["link_backfill_after"].as_string()
        previous = (db.query(cursor).filter(ScrapeLog.source == "goozali", cursor.is_not(None))
                    .order_by(ScrapeLog.ran_at.desc(), ScrapeLog.id.desc()).first())
        rows = (db.query(Job.id, Job.url, Job.title)
                .filter(Job.source == "goozali", Job.apply_url.is_(None), Job.url.is_not(None))
                .order_by(Job.id))
        if previous:
            batch = rows.filter(Job.id > UUID(previous[0])).limit(LINK_BACKFILL_LIMIT).all()
            if batch:
                return batch
        return rows.limit(LINK_BACKFILL_LIMIT).all()


async def _verify_application_link(url):
    url = await _direct_application_link(url)
    if not url:
        return None
    path = urlparse(url).path.rstrip("/")
    key = posting_key(url)
    if not key and path.lower() in ("", "/jobs", "/careers", "/careers/jobs", "/join-us"):
        return None

    async def fetch(requested):
        # The shared checker can identify ATS redirects by posting key. Require an
        # unknown employer site to stay on the posting path instead of its careers index.
        result = await _fetch(requested)
        if result and requested == url:
            _, final, _ = result
            if not _application_link(final) or (not key and urlparse(final).path.rstrip("/") != path):
                return None
        return result

    state, _ = await check_link(url, fetch=fetch)
    return url if state == OPEN else None


def _save_application_link(job_id, source_url, apply_url):
    with SessionLocal() as db:
        job = (db.query(Job).filter(Job.id == job_id, Job.url == source_url,
                                    Job.apply_url.is_(None)).with_for_update().one_or_none())
        if job is None:
            return False
        job.apply_url = apply_url
        job.posting_key = key_of(job)
        classify(job)
        if job.open_reason != MANUAL_REASON:
            job.open_state = job.open_reason = job.open_checked_at = None
        db.commit()
        return True


def _last_scan(db, search_id):
    logs = (db.query(ScrapeLog)
            .filter(ScrapeLog.search_id == search_id, ScrapeLog.source == "goozali",
                    ScrapeLog.error.is_(None))
            .order_by(ScrapeLog.ran_at.desc(), ScrapeLog.id.desc()))
    entries = ((log.source_breakdown or {}).get("goozali") or {} for log in logs)
    latest = next(entries, {})
    watermark = _date(latest.get("completed_through"))
    if watermark is None:
        watermark = next((stamp for entry in entries if (stamp := _date(entry.get("completed_through")))), None)
    return watermark, latest.get("compact_scan") or {}


def _last_watermark(db, search_id):
    return _last_scan(db, search_id)[0]


def _completed_watermark(state, result, existing_ids):
    if (not state.get("loaded") or result.get("error")
            or state.get("stats", {}).get("capped")
            or state.get("stats", {}).get("compact_remaining")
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
                and url.path in ("/api/jobs/map", "/api/jobs/map/slim") and not future.done()):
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
        self.map_links = {}
        self.boards = {"goozali": Board("Goozali", self.list, detail=self.detail,
                                        max_details=50, ignore_hours_old=True)}

    async def fetch_map(self):
        self.pw, self.browser = await _get_browser()
        self.page = await _new_page(self.browser)
        result = await _read_website_map(self.page)
        self.last_request = time.monotonic()
        return result

    async def read_compact_rows(self, codes):
        """Use the same public row request as the site's list view, on its own page."""
        delay = 1.0 - (time.monotonic() - self.last_request)
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            response = await self.page.evaluate("""async (codes) => {
                const response = await fetch('/api/jobs/map/rows', {
                    method: 'POST', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({codes}), signal: AbortSignal.timeout(20000),
                });
                return {status: response.status, data: response.ok ? await response.json() : null};
            }""", codes)
        except Exception:
            raise GoozaliError("Goozali did not return compact job rows") from None
        finally:
            self.last_request = time.monotonic()
        if response["status"] != 200:
            raise GoozaliError(f"Goozali compact job rows returned HTTP {response['status']}")
        data = response["data"]
        rows = data.get("rows") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise GoozaliError("Goozali returned invalid compact job rows")
        requested, seen = set(codes), set()
        for row in rows:
            try:
                identifier = str(UUID(row["id"]))
                if not isinstance(row["jobTitle"], str):
                    raise ValueError
            except (KeyError, TypeError, ValueError, AttributeError):
                raise GoozaliError("Goozali returned invalid compact job rows") from None
            if identifier in seen or _slim_job_code(identifier) not in requested:
                raise GoozaliError("Goozali returned unexpected compact job rows")
            seen.add(identifier)
        return rows

    async def expand_compact_map(self, data, progress, watermark):
        codes = _slim_codes(data)
        after = progress.get("after", -1)
        through = _date(progress.get("through")) or watermark
        if not self.preview:
            # Codes sort consistently even when new jobs change the map's display order.
            # Keep the opening watermark until the cycle ends so later arrivals can
            # still be considered next cycle, even if their codes sort before the cursor.
            codes_to_scan = sorted(code for code in codes if code > after)
        else:
            codes_to_scan = codes[:SLIM_ROWS_PER_REQUEST]
        batch = codes_to_scan[:SLIM_SCAN_LIMIT]
        items = []
        for start in range(0, len(batch), SLIM_ROWS_PER_REQUEST):
            items.extend(await self.read_compact_rows(batch[start:start + SLIM_ROWS_PER_REQUEST]))
        remaining = (len(codes) if self.preview else len(codes_to_scan)) - len(batch)
        about = data["about"]
        self.state.update(
            compact_count=len(codes), compact_remaining=remaining, watermark=through,
            compact_progress={"after": after, "through": through.isoformat()},
            compact_next=({"after": batch[-1], "through": through.isoformat()}
                          if remaining and not self.preview else None),
        )
        capped = about.get("capped") or (
            isinstance(about.get("totalMatching"), int)
            and about["totalMatching"] > data["jobs"]["n"] + (about.get("missingGeoCount") or 0)
        )
        return {"markers": [{"jobs": items}], "missingGeoCount": about.get("missingGeoCount"), "capped": capped}

    async def list(self, client, search, limit):
        now = _now()
        db = SessionLocal()
        try:
            previous, progress = _last_scan(db, search.id)
            existing = set() if self.preview else get_existing_external_ids(db)
            include, exclude = search_title_filters(search, db)
            global_ex, search_ex = build_search_exclude_sets(db, search)
        finally:
            db.close()
        data, headers = await self.fetch_map()
        watermark = _map_watermark(now, headers)
        if isinstance(data, dict) and "slim" in data:
            data = await self.expand_compact_map(data, {} if self.preview else progress, watermark)
        rows, stats = _map_rows(data, search, _window_start(now, previous), now)
        if "compact_count" in self.state:
            stats.update(map_jobs=self.state["compact_count"], compact_remaining=self.state["compact_remaining"])
        if not self.preview:
            self.map_links = {str(UUID(item["id"])): link
                              for marker in data["markers"] for item in marker["jobs"]
                              if item.get("jobStatus") in ("active", "unconfirmed")
                              and (link := _map_application_link(item))}
        for row in rows:
            row["source"] = "goozali"
        def rejection(row):
            return job_boards._rejection(row, search, self.boards, include, exclude, global_ex, search_ex)
        selected, ids = _select_candidates(rows, existing, limit, rejection)
        self.state.update(loaded=True, candidate_ids=ids, stats=stats,
                          watermark=self.state.get("watermark", watermark))
        return selected

    async def detail(self, client, row):
        row["apply_url"] = await _direct_application_link(row.get("apply_url"))
        async with self.lock:
            if self.blocked:
                if row.get("apply_url"):
                    return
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
                if url.scheme != "https" or url.netloc not in LISTING_HOSTS:
                    raise GoozaliError("Goozali redirected a job page outside its website")
                if response.status in (404, 410):
                    raise ListingGone(f"Goozali job page returned HTTP {response.status}")
                if response.status != 200:
                    raise GoozaliError(f"Goozali job page returned HTTP {response.status}")
                if not _listing_id(response.url) or _listing_id(response.url) != _listing_id(row["url"]):
                    raise ListingGone("Goozali redirected away from the requested listing")
                detail = _parse_detail(await self.page.content())
                if row["title"].casefold() not in detail["title"].casefold():
                    raise GoozaliError("Goozali returned an unrecognized job page")
                row["description"] = detail["description"]
                row["apply_url"] = row["apply_url"] or await _direct_application_link(detail["apply_url"])
            except ListingGone:
                if not row.get("apply_url"):
                    raise
            except Exception as exc:
                self.blocked = str(exc) if isinstance(exc, GoozaliError) else "Goozali job page failed"
                if not row.get("apply_url"):
                    raise GoozaliError(self.blocked) from None

    async def backfill_links(self, entry):
        if self.blocked:
            return
        entry["links_backfilled"] = 0
        for job_id, url, title in _link_backfill_batch():
            entry["link_backfill_after"] = str(job_id)
            listing = _listing_id(url)
            if not listing or not title:
                continue
            candidate = _application_link(self.map_links.get(listing))
            link = await _verify_application_link(candidate)
            if not link:
                row = {"url": f"{BASE}/jobs/{listing}", "title": title}
                try:
                    await self.detail(None, row)
                except ListingGone:
                    continue
                except GoozaliError as exc:
                    entry["link_backfill_error"] = str(exc)
                    return
                if row.get("apply_url") != candidate:
                    link = await _verify_application_link(row.get("apply_url"))
            if link and _save_application_link(job_id, url, link):
                entry["links_backfilled"] += 1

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
            if "compact_progress" in site.state:
                progress = site.state["compact_progress"] if entry["pending"] else site.state["compact_next"]
                if progress:
                    entry["compact_scan"] = progress
            stamp = _completed_watermark(site.state, result, existing)
            if stamp is not None:
                entry["completed_through"] = stamp.isoformat()
            await site.backfill_links(entry)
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
            if stats.get("compact_remaining"):
                result["preview_note"] += " Preview uses one batch of the compact map."
        return result
    finally:
        await site.close()


@_one_site_at_a_time
async def check_connection():
    """Check the public map without creating a search or saving any jobs."""
    site = _Website(None, preview=True)
    try:
        data, _ = await site.fetch_map()
        if isinstance(data, dict) and "slim" in data:
            codes = _slim_codes(data)
            if codes:
                await site.read_compact_rows(codes[:1])
            about = data["about"]
            return {"ok": True, "mapped_jobs": len(codes), "unmapped_jobs": about.get("missingGeoCount", 0),
                    "incomplete": bool(about.get("capped"))}
        now = _now()
        _, stats = _map_rows(data, SimpleNamespace(search_term="", location="", is_remote=None),
                             _three_months_before(now), now)
        return {"ok": True, "mapped_jobs": stats["map_jobs"], "unmapped_jobs": stats["missing_geo"],
                "incomplete": stats["capped"]}
    finally:
        await site.close()
