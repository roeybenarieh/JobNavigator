"""Goozali's time window and map coverage, without contacting the website."""
import asyncio
import base64
import struct
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest

from backend.models.db import Job, ScrapeLog, Search
from backend.scraper._shared import job_boards
from backend.scraper._shared.dedup import make_external_id
from backend.scraper._shared.urls import outbound_routes
from backend.scraper.sources import goozali

UTC = timezone.utc
NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)


def job(number, *, created="2026-12-24T10:00:00+00:00",
        posted="2026-12-20T10:00:00+00:00", kind="published"):
    return {
        "id": f"00000000-0000-4000-8000-{number:012d}",
        "jobTitle": f"Python Engineer {number}",
        "companyName": "Acme",
        "location": "Tel Aviv",
        "workMode": "Hybrid",
        "createdAt": created,
        "postedAt": posted,
        "postedAtKind": kind,
        "jobStatus": "active",
        "techStack": ["Python"],
    }


def search(**kwargs):
    values = dict(search_term="", location="", is_remote=None)
    values.update(kwargs)
    return SimpleNamespace(**values)


def map_data(*jobs, missing=0):
    return {"markers": [{"jobs": list(jobs)}], "missingGeoCount": missing,
            "capped": False, "totalMatching": len(jobs) + missing}


def slim_map(*identifiers):
    codes = [goozali._slim_job_code(identifier) for identifier in identifiers]

    def packed(fmt, values):
        return base64.b64encode(struct.pack(f"<{len(values)}{fmt}", *values)).decode()

    count = len(codes)
    return {
        "slim": 1, "about": {"missingGeoCount": 2, "totalMatching": count + 2, "capped": False},
        "companies": [["Acme", None, None, None]], "pins": [["p", 32.1, 34.8, "office", 0, "Tel Aviv", []]],
        "jobs": {"n": count, "code": packed("I", codes), "pin": packed("H", [0] * count),
                 "company": packed("H", [0] * count), "bits": packed("B", [1] * count)},
    }


def test_compact_map_rejects_truncated_and_invalid_columns():
    payload = slim_map(job(1)["id"])
    payload["jobs"]["pin"] = "AQA="
    with pytest.raises(goozali.GoozaliError, match="compact map"):
        goozali._slim_codes(payload)
    payload["jobs"]["pin"] = ""
    with pytest.raises(goozali.GoozaliError, match="compact map"):
        goozali._slim_codes(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("response, message", [
    ({"status": 429, "data": None}, "HTTP 429"),
    ({"status": 200, "data": {"rows": [job(2)]}}, "unexpected compact job rows"),
    ({"status": 200, "data": {"rows": [{}]}}, "invalid compact job rows"),
])
async def test_compact_row_hydration_reports_bad_responses(response, message):
    class RowPage:
        async def evaluate(self, script, codes):
            assert codes == [goozali._slim_job_code(job(1)["id"])]
            return response

    site = goozali._Website(search())
    site.page = RowPage()
    with pytest.raises(goozali.GoozaliError, match=message):
        await site.read_compact_rows([goozali._slim_job_code(job(1)["id"])])


@pytest.mark.asyncio
async def test_compact_scan_resumes_and_keeps_watermark_until_last_batch(test_db, monkeypatch):
    from backend.scraper import orchestrator

    config = Search(name="Goozali compact", search_mode="goozali", results_wanted=10)
    test_db.add(config)
    test_db.commit()
    items = [dict(job(n), positionLink=f"https://jobs.goozali.com/jobs/{job(n)['id']}")
             for n in (1, 2)]
    items[1]["applyUrl"] = "https://careers.example.org/jobs/42"
    by_code = {goozali._slim_job_code(item["id"]): item for item in items}
    map_codes = sorted(by_code, reverse=True)
    monkeypatch.setattr(goozali, "SLIM_SCAN_LIMIT", 1)
    monkeypatch.setattr(goozali, "_now", lambda: NOW)

    async def fetch_map(self):
        return slim_map(*(by_code[code]["id"] for code in map_codes)), {}

    async def read_rows(self, codes):
        return [by_code[code] for code in codes]

    async def detail(self, client, row):
        row["description"] = "A full description."

    async def no_analysis(*args, **kwargs):
        return None

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    monkeypatch.setattr(goozali._Website, "read_compact_rows", read_rows)
    monkeypatch.setattr(goozali._Website, "detail", detail)
    monkeypatch.setattr(job_boards, "analyze_inline", no_analysis)

    first = await goozali.run(config)
    entry = first["source_breakdown"]["goozali"]
    assert first["new_jobs"] == 1
    assert entry["compact_remaining"] == 1
    assert "completed_through" not in entry
    orchestrator._record_search_log(test_db, config, first)
    second = await goozali.run(config)
    assert second["new_jobs"] == 1
    assert second["source_breakdown"]["goozali"]["completed_through"]
    jobs = {row.title: row for row in test_db.query(Job)}
    assert jobs["Python Engineer 1"].apply_url is None
    assert jobs["Python Engineer 2"].apply_url == items[1]["applyUrl"]


def test_three_calendar_months_clamps_end_of_month():
    assert goozali._three_months_before(datetime(2027, 5, 31, 14, tzinfo=UTC)) == datetime(
        2027, 2, 28, 14, tzinfo=UTC
    )
    assert goozali._three_months_before(NOW) == datetime(2026, 9, 25, 12, tzinfo=UTC)


def test_cutoff_is_last_completed_scan_but_never_more_than_three_months():
    assert goozali._window_start(NOW, None) == datetime(2026, 9, 25, 12, tzinfo=UTC)
    recent = datetime(2026, 12, 23, 9, tzinfo=UTC)
    assert goozali._window_start(NOW, recent) == recent
    assert goozali._window_start(NOW, datetime(2026, 1, 1, tzinfo=UTC)) == datetime(
        2026, 9, 25, 12, tzinfo=UTC
    )


def test_rows_use_first_seen_for_the_window_and_flag_estimated_posting_dates():
    rows, stats = goozali._map_rows(
        map_data(
            job(1),
            job(2, created="2026-12-22T10:00:00+00:00"),
            job(3, posted="2026-09-01T10:00:00+00:00"),
            job(4, posted=None, kind=None),
            job(5, kind="updated"),
            job(6, posted="2026-12-26T00:00:00+00:00"),
            missing=2,
        ),
        search(),
        since=datetime(2026, 12, 23, tzinfo=UTC),
        now=NOW,
    )
    # job 2 was first seen before the cutoff; job 3 is published before the three-month limit.
    assert [row["ref"] for row in rows] == [job(n)["id"] for n in (1, 4, 5, 6)]
    assert stats["estimated"] == 2
    assert stats["undated"] == 0
    assert stats["missing_geo"] == 2
    by_ref = {row["ref"]: row for row in rows}
    assert by_ref[job(1)["id"]]["posted"] == "2026-12-20T10:00:00+00:00"
    assert not by_ref[job(1)["id"]]["date_estimated"]
    assert by_ref[job(4)["id"]]["posted"] is None and by_ref[job(4)["id"]]["date_estimated"]
    assert by_ref[job(5)["id"]]["posted"] is None and by_ref[job(5)["id"]]["date_estimated"]
    assert not by_ref[job(6)["id"]]["date_estimated"]


def test_jobs_without_a_usable_first_seen_date_are_skipped_and_counted():
    rows, stats = goozali._map_rows(
        map_data(job(1, created=None), job(2, created="bad"),
                 job(3, created="2027-01-01T00:00:00Z")),
        search(), since=goozali._three_months_before(NOW), now=NOW,
    )
    assert rows == []
    assert stats["undated"] == 2


def test_term_city_and_remote_filters_are_explicit():
    remote = dict(job(1), workMode="Remote")
    onsite = dict(job(2), workMode="On-site")
    rows, _ = goozali._map_rows(
        map_data(remote, onsite), search(search_term="python", location="Tel Aviv", is_remote=True),
        since=goozali._three_months_before(NOW), now=NOW,
    )
    assert [row["ref"] for row in rows] == [remote["id"]]


def test_several_cities_are_separated_by_semicolons():
    rows, _ = goozali._map_rows(
        map_data(job(1), dict(job(2), location="Herzliya (Hybrid)"), dict(job(3), location="Haifa")),
        search(location="Tel Aviv, Israel; herzliya;"),
        since=goozali._three_months_before(NOW), now=NOW,
    )
    assert [row["ref"] for row in rows] == [job(1)["id"], job(2)["id"]]


def test_city_filter_keeps_jobs_located_only_as_israel():
    rows, _ = goozali._map_rows(
        map_data(dict(job(1), location="Israel"), dict(job(2), location="Israel (Hybrid)"),
                 dict(job(3), location="Haifa, Israel"), dict(job(4), location="")),
        search(location="Tel Aviv"), since=goozali._three_months_before(NOW), now=NOW,
    )
    assert [row["ref"] for row in rows] == [job(1)["id"], job(2)["id"]]


def test_onsite_only_filter_excludes_hybrid_and_remote():
    onsite = dict(job(1), workMode="On-site")
    hybrid = dict(job(2), workMode="Hybrid")
    remote = dict(job(3), workMode="Remote")
    rows, _ = goozali._map_rows(
        map_data(onsite, hybrid, remote), search(is_remote=False),
        since=goozali._three_months_before(NOW), now=NOW,
    )
    assert [row["ref"] for row in rows] == [onsite["id"]]


def test_malformed_map_is_an_error_not_a_successful_empty_scan():
    with pytest.raises(goozali.GoozaliError):
        goozali._map_rows({"markers": "not a list"}, search(), since=NOW, now=NOW)


def test_unexplained_missing_map_rows_mark_the_scan_incomplete():
    data = map_data(job(1), missing=2)
    data["totalMatching"] = 5
    _, stats = goozali._map_rows(data, search(), since=goozali._three_months_before(NOW), now=NOW)
    assert stats["capped"] is True


def test_watermark_accounts_for_stale_cache():
    headers = {"age": "900", "date": "Fri, 25 Dec 2026 11:45:00 GMT"}
    assert goozali._map_watermark(NOW, headers) <= datetime(2026, 12, 25, 11, 45, tzinfo=UTC)


def test_job_detail_parser_keeps_only_board_content_and_safe_apply_url():
    html = """
      <section><h2>Description</h2><div data-job-markdown><p>Build <b>great</b> things.</p></div></section>
      <a href="https://careers.example.org/jobs/42">Apply</a>
      <a href="javascript:alert(1)">Apply</a>
    """
    detail = goozali._parse_detail(html)
    assert "Build great things." in detail["description"]
    assert detail["apply_url"] == "https://careers.example.org/jobs/42"


def test_job_detail_rejects_private_and_credentialed_apply_links():
    html = """
      <a href="https://127.0.0.1/admin">Apply</a>
      <a href="https://name:password@example.com/path">Apply</a>
      <a href="https://careers.example.org/jobs/42">Apply</a>
    """
    assert goozali._parse_detail(html)["apply_url"] == "https://careers.example.org/jobs/42"


@pytest.mark.parametrize("link, expected", [
    ("https://careers.example.org/jobs/42", "https://careers.example.org/jobs/42"),
    ("https://jobs.goozali.com/jobs/42", None),
    ("https://www.linkedin.com/jobs/view/42", None),
    ("https://127.1/jobs/42", None),
    ("https://[broken", None),
])
def test_import_captures_a_safe_map_apply_url_without_changing_source_identity(link, expected):
    item = dict(job(1), applyUrl=link)
    rows, _ = goozali._map_rows(map_data(item), search(), goozali._three_months_before(NOW), NOW)
    assert rows[0]["apply_url"] == expected
    assert rows[0]["url"] == f"https://goozali.com/jobs/{item['id']}"


def test_job_details_recognize_apply_now_and_skip_other_job_boards():
    html = """
      <div data-job-markdown><a href="https://another.example.org/jobs/42">Apply</a></div>
      <a href="https://www.linkedin.com/jobs/view/42">Apply</a>
      <a href="https://careers.example.org/jobs/42"><span>Apply now</span></a>
    """
    assert goozali._parse_detail(html)["apply_url"] == "https://careers.example.org/jobs/42"


def test_failed_and_partial_scans_do_not_advance_watermark(test_db):
    row = Search(name="Goozali", search_mode="goozali")
    test_db.add(row)
    test_db.flush()
    test_db.add_all([
        ScrapeLog(search_id=row.id, source="goozali", error=None,
                  source_breakdown={"goozali": {"completed_through": "2026-12-20T08:00:00+00:00"}},
                  ran_at=datetime(2026, 12, 20, 9, tzinfo=UTC)),
        ScrapeLog(search_id=row.id, source="goozali", error=None,
                  source_breakdown={"goozali": {"pending": 10}},
                  ran_at=datetime(2026, 12, 23, 9, tzinfo=UTC)),
        ScrapeLog(search_id=row.id, source="goozali", error="failed",
                  source_breakdown={"goozali": {"completed_through": "2026-12-24T08:00:00+00:00"}},
                  ran_at=datetime(2026, 12, 24, 9, tzinfo=UTC)),
    ])
    test_db.commit()
    assert goozali._last_watermark(test_db, row.id) == datetime(2026, 12, 20, 8, tzinfo=UTC)


def test_completed_watermark_requires_every_candidate_and_no_source_error():
    state = {"loaded": True, "watermark": NOW, "candidate_ids": {"one", "two"},
             "stats": {"capped": False}}
    assert goozali._completed_watermark(state, {"error": None}, {"one", "two"}) == NOW
    assert goozali._completed_watermark(state, {"error": None}, {"one"}) is None
    assert goozali._completed_watermark(state, {"error": "failed"}, {"one", "two"}) is None
    state["stats"]["capped"] = True
    assert goozali._completed_watermark(state, {"error": None}, {"one", "two"}) is None


def test_source_window_is_not_overridden_by_generic_24_hour_default():
    row = job_boards.make_row(title="Engineer", company="Acme", source="goozali",
                              posted="2026-12-01T00:00:00+00:00")
    settings = SimpleNamespace(company_filter=[], is_remote=None, location="", hours_old=24)
    board = job_boards.Board("Goozali", lambda *_: None, ignore_hours_old=True)
    assert job_boards._rejection(row, settings, {"goozali": board}, [], [], set(), set()) is None


def test_backfill_skips_existing_and_rejected_jobs_before_applying_limit():
    rows, _ = goozali._map_rows(
        map_data(job(1), job(2), job(3), job(4)), search(),
        since=goozali._three_months_before(NOW), now=NOW,
    )
    existing = {make_external_id(rows[0]["company"], rows[0]["title"], rows[0]["url"])}
    selected, candidates = goozali._select_candidates(
        rows, existing, 1, lambda row: "excluded" if row["ref"] == job(2)["id"] else None
    )
    assert [r["ref"] for r in selected] == [job(3)["id"]]
    assert candidates == {
        make_external_id(r["company"], r["title"], r["url"]) for r in rows[2:]
    }


def test_last_watermark_ignores_logs_of_another_search(test_db):
    one = Search(name="one", search_mode="goozali")
    two = Search(name="two", search_mode="goozali")
    test_db.add_all([one, two])
    test_db.flush()
    test_db.add(ScrapeLog(search_id=one.id, source="goozali", error=None,
                          source_breakdown={"goozali": {"completed_through": NOW.isoformat()}}))
    test_db.commit()
    assert goozali._last_watermark(test_db, two.id) is None


@pytest.mark.asyncio
async def test_existing_jobs_get_verified_links_in_place_across_incremental_runs(test_db, monkeypatch):
    from backend.scraper import orchestrator

    config = Search(name="Goozali", search_mode="goozali", results_wanted=10)
    test_db.add(config)
    test_db.flush()
    gone, live = [f"https://goozali.com/jobs/{job(n)['id']}" for n in (1, 2)]
    old_link = "https://careers.example.org/jobs/old"
    direct_link = "https://careers.example.org/jobs/42"
    test_db.add_all([
        Job(id=UUID(int=1), external_id="gone", source="goozali", title="Python Engineer 1",
            url=gone, search_id=config.id),
        Job(id=UUID(int=2), external_id="live", source="goozali", title="Python Engineer 2",
            url=live, search_id=config.id, status="applied", saved=True, open_state="closed"),
        Job(external_id="linked", source="goozali", url=live, apply_url=old_link),
        Job(external_id="other-board", source="indeed", url=live),
    ])
    test_db.commit()
    monkeypatch.setattr(goozali, "LINK_BACKFILL_LIMIT", 1)

    async def fetch_map(self):
        return map_data(), {}

    async def detail(self, client, row):
        row["apply_url"] = old_link if row["url"] == gone else direct_link

    async def check_link(url, *, fetch):
        return ("closed", "404") if url == old_link else ("open", "")

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    monkeypatch.setattr(goozali._Website, "detail", detail)
    monkeypatch.setattr(goozali, "check_link", check_link)

    first = await goozali.run(config)
    assert first["source_breakdown"]["goozali"]["links_backfilled"] == 0
    orchestrator._record_search_log(test_db, config, first)
    second = await goozali.run(config)
    assert second["source_breakdown"]["goozali"]["links_backfilled"] == 1
    test_db.expire_all()
    jobs = {row.external_id: row for row in test_db.query(Job)}
    assert jobs["live"].apply_url == direct_link
    assert jobs["live"].link_kind == "direct"
    assert outbound_routes(jobs["live"].url, jobs["live"].apply_url)["link"] == direct_link
    assert jobs["live"].url == live
    assert jobs["live"].saved and jobs["live"].status == "applied"
    assert jobs["live"].open_state is None
    assert jobs["gone"].apply_url is None
    assert jobs["other-board"].apply_url is None
    assert jobs["linked"].apply_url == old_link


@pytest.mark.asyncio
async def test_map_link_backfills_a_saved_job_older_than_the_import_window(test_db, monkeypatch):
    config = Search(name="Goozali", search_mode="goozali", results_wanted=10)
    test_db.add(config)
    test_db.flush()
    link = "https://careers.example.org/jobs/42"
    item = dict(job(1, created="2026-01-01T00:00:00Z"), applyUrl=link)
    previous = Job(external_id="saved", source="goozali", title=item["jobTitle"],
                   url=f"https://goozali.com/jobs/{item['id']}", search_id=config.id,
                   open_state="closed", open_reason="Closed by you")
    test_db.add(previous)
    test_db.commit()
    monkeypatch.setattr(goozali, "_now", lambda: NOW)

    async def fetch_map(self):
        return map_data(item), {}

    async def fetch(url):
        return 200, url, "<h1>Python Engineer 1</h1>"

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    monkeypatch.setattr(goozali, "_fetch", fetch)
    result = await goozali.run(config)
    test_db.refresh(previous)
    assert result["new_jobs"] == 0
    assert previous.apply_url == link
    assert previous.open_reason == "Closed by you"


@pytest.mark.asyncio
async def test_application_link_backfill_rejects_redirect_to_careers_index(monkeypatch):
    async def fetch(url):
        return 200, "https://careers.example.org/careers/", "<h1>Open roles</h1>"

    monkeypatch.setattr(goozali, "_fetch", fetch)
    assert await goozali._verify_application_link("https://careers.example.org/our-team/42") is None


class FakeResponse:
    def __init__(self, url, status=200, body=None):
        self.url, self.status, self.body = url, status, body
        self.headers = {"age": "0"}

    async def json(self):
        return self.body


class FakePage:
    def __init__(self, page_status=200, map_status=200, compact=False):
        self.page_status, self.map_status = page_status, map_status
        self.compact = compact
        self.listener = None

    def on(self, event, listener):
        assert event == "response"
        self.listener = listener

    def remove_listener(self, event, listener):
        assert self.listener == listener
        self.listener = None

    async def goto(self, url, **kwargs):
        if self.page_status == 200:
            path = "/api/jobs/map/slim" if self.compact else "/api/jobs/map"
            data = slim_map(job(1)["id"]) if self.compact else map_data(job(1))
            self.listener(FakeResponse(f"https://goozali.com{path}", self.map_status, data))
        return FakeResponse("https://goozali.com/he", self.page_status)


@pytest.mark.asyncio
async def test_reads_website_map_from_the_page_response():
    page = FakePage()
    data, headers = await goozali._read_website_map(page)
    assert data["markers"][0]["jobs"][0]["id"] == job(1)["id"]
    assert headers["age"] == "0"
    assert page.listener is None


@pytest.mark.asyncio
async def test_reads_compact_map_from_the_page_response():
    data, _ = await goozali._read_website_map(FakePage(compact=True))
    assert data["jobs"]["n"] == 1


@pytest.mark.asyncio
async def test_blocked_website_is_an_error_and_listener_is_removed():
    page = FakePage(page_status=403)
    with pytest.raises(goozali.GoozaliError, match="403"):
        await goozali._read_website_map(page)
    assert page.listener is None


@pytest.mark.asyncio
async def test_blocked_map_is_not_treated_as_empty_results():
    with pytest.raises(goozali.GoozaliError, match="429"):
        await goozali._read_website_map(FakePage(map_status=429))


@pytest.mark.asyncio
async def test_backfill_resumes_before_watermark_and_new_runs_use_last_completed_scan(test_db, monkeypatch):
    from backend.models.db import Job
    from backend.scraper import orchestrator

    row = Search(name="Goozali", search_mode="goozali", results_wanted=1, hours_old=24,
                 search_term="", location="", is_remote=None, sources=[],
                 title_include_keywords=[], title_exclude_keywords=[],
                 company_filter=[], company_exclude=[], exclude_active_companies=False)
    test_db.add(row)
    test_db.commit()
    data = map_data(job(1), job(2), job(3, created="2026-12-25T12:30:00+00:00"))
    now = [NOW]
    monkeypatch.setattr(goozali, "_now", lambda: now[0])

    async def fetch_map(self):
        return data, {"age": "0"}

    async def detail(self, client, item):
        item["description"] = "A job description."

    async def no_analysis(*args, **kwargs):
        return None

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    monkeypatch.setattr(goozali._Website, "detail", detail)
    monkeypatch.setattr(job_boards, "analyze_inline", no_analysis)

    first = await goozali.run(row)
    assert first["new_jobs"] == 1
    assert first["source_breakdown"]["goozali"]["pending"] == 1
    assert "completed_through" not in first["source_breakdown"]["goozali"]
    orchestrator._record_search_log(test_db, row, first)

    second = await goozali.run(row)
    assert second["new_jobs"] == 1
    assert second["source_breakdown"]["goozali"]["completed_through"]
    orchestrator._record_search_log(test_db, row, second)

    now[0] = datetime(2026, 12, 25, 13, tzinfo=UTC)
    third = await goozali.run(row)
    assert third["new_jobs"] == 1
    assert sorted(j.title for j in test_db.query(Job).all()) == [
        "Python Engineer 1", "Python Engineer 2", "Python Engineer 3",
    ]


@pytest.mark.asyncio
async def test_website_error_does_not_produce_a_completed_watermark(test_db, monkeypatch):
    row = Search(name="Goozali", search_mode="goozali", results_wanted=10, hours_old=24,
                 sources=[], title_include_keywords=[], title_exclude_keywords=[],
                 company_filter=[], company_exclude=[], exclude_active_companies=False)
    test_db.add(row)
    test_db.commit()

    async def fail(self):
        raise goozali.GoozaliError("Goozali returned HTTP 403")

    monkeypatch.setattr(goozali._Website, "fetch_map", fail)
    result = await goozali.run(row)
    assert "403" in result["error"]
    assert "completed_through" not in result["source_breakdown"]["goozali"]


@pytest.mark.asyncio
async def test_a_valid_posting_without_description_does_not_block_the_backfill():
    class DetailPage:
        async def goto(self, url, **kwargs):
            return FakeResponse(url, 200)

        async def content(self):
            return "<h1>Python Engineer 1</h1><p>No description available.</p>"

    site = goozali._Website(search())
    site.page = DetailPage()
    row = {"title": "Python Engineer 1", "url": "https://goozali.com/jobs/00000000-0000-4000-8000-000000000001"}
    await site.detail(None, row)
    assert row["description"] == ""
    assert site.blocked is None


@pytest.mark.asyncio
async def test_structured_employer_link_survives_a_removed_or_blocked_source_page():
    url = f"https://goozali.com/jobs/{job(1)['id']}"
    employer = "https://careers.example.org/jobs/42"

    class DetailPage:
        def __init__(self, status):
            self.status = status

        async def goto(self, url, **kwargs):
            return FakeResponse(url, self.status)

    for status in (404, 403):
        site = goozali._Website(search())
        site.page = DetailPage(status)
        row = {"title": "Python Engineer 1", "url": url, "apply_url": employer}
        await site.detail(None, row)
        assert row["apply_url"] == employer
        assert bool(site.blocked) is (status == 403)


@pytest.mark.asyncio
async def test_not_found_page_with_http_200_does_not_block_other_listings():
    class DetailPage:
        async def goto(self, url, **kwargs):
            return FakeResponse(url, 200)

        async def content(self):
            return "<title>המשרה לא נמצאה | גוזלי</title><h1>הדף לא נמצא</h1>"

    site = goozali._Website(search())
    site.page = DetailPage()
    row = {"title": "Python Engineer 1", "url": f"https://goozali.com/jobs/{job(1)['id']}"}
    with pytest.raises(goozali.ListingGone):
        await site.detail(None, row)
    assert site.blocked is None


@pytest.mark.asyncio
async def test_unrecognized_job_page_is_not_saved_as_an_empty_description():
    class DetailPage:
        async def goto(self, url, **kwargs):
            return FakeResponse(url, 200)

        async def content(self):
            return "<h1>Access denied</h1>"

    site = goozali._Website(search())
    site.page = DetailPage()
    row = {"title": "Python Engineer 1", "url": "https://goozali.com/jobs/00000000-0000-4000-8000-000000000001"}
    with pytest.raises(goozali.GoozaliError, match="job page"):
        await site.detail(None, row)


@pytest.mark.asyncio
async def test_detail_block_is_reported_and_does_not_complete_the_scan(test_db, monkeypatch):
    row = Search(name="Goozali", search_mode="goozali", results_wanted=10, hours_old=24,
                 sources=[], title_include_keywords=[], title_exclude_keywords=[],
                 company_filter=[], company_exclude=[], exclude_active_companies=False)
    test_db.add(row)
    test_db.commit()
    monkeypatch.setattr(goozali, "_now", lambda: NOW)

    async def fetch_map(self):
        return map_data(job(1)), {}

    async def blocked_detail(self, client, item):
        self.blocked = "Goozali job page returned HTTP 403"
        raise goozali.GoozaliError(self.blocked)

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    monkeypatch.setattr(goozali._Website, "detail", blocked_detail)
    result = await goozali.run(row)
    assert "403" in result["error"]
    assert result["source_breakdown"]["goozali"]["pending"] == 1
    assert "completed_through" not in result["source_breakdown"]["goozali"]


@pytest.mark.asyncio
async def test_preview_reports_a_blocked_detail_page(test_db, monkeypatch):
    row = Search(name="Goozali", search_mode="goozali", results_wanted=10, hours_old=24,
                 sources=[], title_include_keywords=[], title_exclude_keywords=[],
                 company_filter=[], company_exclude=[], exclude_active_companies=False)
    test_db.add(row)
    test_db.commit()
    monkeypatch.setattr(goozali, "_now", lambda: NOW)

    async def fetch_map(self):
        return map_data(job(1)), {}

    async def blocked_detail(self, client, item):
        self.blocked = "Goozali job page returned HTTP 403"
        raise goozali.GoozaliError(self.blocked)

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    monkeypatch.setattr(goozali._Website, "detail", blocked_detail)
    result = await goozali.preview(row, test_db)
    assert "403" in result["source_errors"]["goozali"]


def test_quiet_incremental_run_is_healthy_but_empty_source_is_not():
    from backend.scraper.orchestrator import run_is_warning

    result = {"jobs_found": 0, "error": None}
    healthy = {"goozali": {"returned": 120, "incremental": True}}
    empty = {"goozali": {"returned": 0, "incremental": True}}
    assert not run_is_warning(result, healthy)
    assert run_is_warning(result, empty)


def test_run_summary_reports_incomplete_coverage_and_pending_backfill():
    from backend.scraper.orchestrator import summarize_search_run

    result = {"jobs_found": 2, "new_jobs": 2,
              "source_breakdown": {"goozali": {
                  "returned": 100, "missing_geo": 3, "undated": 4, "estimated": 6, "pending": 5,
              }}}
    summary = summarize_search_run("Goozali", result)
    assert "3 unmapped" in summary
    assert "4 without a first-seen date skipped" in summary
    assert "6 with an estimated posting date" in summary
    assert "5 pending" in summary


def test_goozali_is_a_background_testable_search_mode():
    from backend.scraper import search_modes

    mode = search_modes.get_mode("goozali")
    assert mode is not None
    assert mode.module == "goozali"
    assert mode.background_test
    assert not mode.extension


@pytest.mark.asyncio
async def test_settings_connection_check_reports_map_coverage(monkeypatch):
    from backend.api.routes_settings import check_goozali_connection

    async def fetch_map(self):
        return map_data(job(1), missing=2), {}

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    assert await check_goozali_connection() == {
        "ok": True, "mapped_jobs": 1, "unmapped_jobs": 2, "incomplete": False,
    }


@pytest.mark.asyncio
async def test_settings_connection_check_reports_an_incomplete_map(monkeypatch):
    from backend.api.routes_settings import check_goozali_connection

    async def fetch_map(self):
        data = map_data(job(1))
        data["capped"] = True
        return data, {}

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    result = await check_goozali_connection()
    assert result["incomplete"] is True


def test_settings_connection_endpoint_is_registered(api_client, test_db, monkeypatch):
    from backend.models.db import Setting
    test_db.add(Setting(key="dashboard_api_key", value=""))
    test_db.commit()

    async def fetch_map(self):
        return map_data(job(1), missing=2), {}

    monkeypatch.setattr(goozali._Website, "fetch_map", fetch_map)
    response = api_client.post("/api/settings/goozali/check")
    assert response.status_code == 200
    assert response.json()["unmapped_jobs"] == 2


@pytest.mark.asyncio
async def test_settings_connection_check_reports_failure_without_sensitive_details(monkeypatch):
    from fastapi import HTTPException
    from backend.api.routes_settings import check_goozali_connection

    async def fail(self):
        raise goozali.GoozaliError("Goozali returned HTTP 403")

    monkeypatch.setattr(goozali._Website, "fetch_map", fail)
    with pytest.raises(HTTPException) as error:
        await check_goozali_connection()
    assert error.value.status_code == 502
    assert "403" in error.value.detail


@pytest.mark.asyncio
async def test_concurrent_goozali_runs_share_a_single_browser_slot(monkeypatch):
    entered = asyncio.Event()
    release = asyncio.Event()
    active = 0
    max_active = 0

    async def run_engine(search, boards):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        entered.set()
        await release.wait()
        active -= 1
        return {"error": None, "source_breakdown": {}}

    monkeypatch.setattr(job_boards, "run", run_engine)
    first = asyncio.create_task(goozali.run(search()))
    await entered.wait()
    second = asyncio.create_task(goozali.run(search()))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, second)
    assert max_active == 1
