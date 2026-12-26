"""A worldwide Indeed search fans out without losing country-specific failures."""
from types import SimpleNamespace

import pandas as pd


def _search():
    return SimpleNamespace(
        country="", location="", sources=["linkedin", "indeed"], search_term="clinical",
        results_wanted=10, hours_old=24, job_type="fulltime", is_remote=None,
    )


def test_worldwide_indeed_queries_every_country_and_other_boards_once(monkeypatch):
    from backend.scraper.sources import jobspy as source

    monkeypatch.setattr(source, "_indeed_countries", lambda: ["canada", "germany"])
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        country = kwargs.get("country_indeed")
        return pd.DataFrame([{"site": kwargs["site_name"][0], "id": country or "linkedin"}])

    frame, errors = source.fetch_jobspy(_search(), source.jobspy_kwargs(_search()), fake)
    assert [c["site_name"] for c in calls] == [["linkedin"], ["indeed"], ["indeed"]]
    assert [c.get("country_indeed") for c in calls] == [None, "canada", "germany"]
    assert len(frame) == 3
    assert errors == {}


def test_worldwide_indeed_reports_country_errors_and_stops_on_rate_limit(monkeypatch):
    from backend.scraper.sources import jobspy as source

    monkeypatch.setattr(source, "_indeed_countries", lambda: ["canada", "germany", "france"])
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        frame = pd.DataFrame()
        if kwargs.get("country_indeed") == "germany":
            frame.attrs["errors"] = {"indeed": "response status code 429"}
        return frame

    _, errors = source.fetch_jobspy(_search(), source.jobspy_kwargs(_search()), fake)
    assert len(calls) == 3
    assert "germany" in errors["indeed"]
    assert "france" in errors["indeed"]


def test_country_specific_search_keeps_a_single_jobspy_call():
    from backend.scraper.sources import jobspy as source

    search = _search()
    search.country = "canada"
    calls = []
    def fake(**kwargs):
        calls.append(kwargs)
        return pd.DataFrame()

    source.fetch_jobspy(search, source.jobspy_kwargs(search), fake)
    assert len(calls) == 1
    assert calls[0]["country_indeed"] == "canada"


def test_worldwide_indeed_ignores_location_but_other_boards_keep_it(monkeypatch):
    from backend.scraper.sources import jobspy as source

    monkeypatch.setattr(source, "_indeed_countries", lambda: ["canada"])
    search = _search()
    search.location = "Europe"
    calls = []
    def fake(**kwargs):
        calls.append(kwargs)
        return pd.DataFrame()

    source.fetch_jobspy(search, source.jobspy_kwargs(search), fake)
    assert calls[0]["location"] == "Europe"
    assert calls[1]["location"] == ""


def test_country_failure_does_not_discard_other_results(monkeypatch):
    from backend.scraper.sources import jobspy as source

    monkeypatch.setattr(source, "_indeed_countries", lambda: ["canada", "germany"])
    def fake(**kwargs):
        if kwargs.get("country_indeed") == "canada":
            raise ValueError("temporary error")
        return pd.DataFrame([{"site": kwargs["site_name"][0]}])

    frame, errors = source.fetch_jobspy(_search(), source.jobspy_kwargs(_search()), fake)
    assert len(frame) == 2
    assert "canada" in errors["indeed"]


def test_shared_fetch_trims_each_indeed_country_independently():
    from backend.scraper.sources.jobspy import trim_postings

    frame = pd.DataFrame([
        {"site": "indeed", "_jn_indeed_country": country, "id": f"{country}-{i}"}
        for country in ("canada", "germany") for i in range(3)
    ])
    result = trim_postings(frame, results_wanted=2, hours_old=24, fetched_results=3, fetched_hours=24)
    assert list(result["id"]) == ["canada-0", "canada-1", "germany-0", "germany-1"]
