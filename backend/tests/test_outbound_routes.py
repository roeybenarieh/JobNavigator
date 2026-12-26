"""Outbound links: which link the Open button takes, and which choices would strip a referral (urls.outbound_routes).

A referral is never stripped by default. Board and ad tags are removed by default, as before."""
import pytest

from backend.models.db import Job
from backend.scraper._shared.urls import clean_outbound_url, outbound_routes, referral_params

DREAMGROUP = "https://dreamgroup.com/comeet-positions/senior-backend-engineer-detection-0336d"
REFERRAL = DREAMGROUP + "?coref=1.11.pCE_1911"
PAN_WORKDAY = (
    "https://paloaltonetworks.wd5.myworkdayjobs.com/panwexternalcareers/job/Office---Israel---Tel-Aviv/"
    "Senior-Principal-Backend-Engineer---Cortex-Platform-and-Application_JR-023719/apply"
)
LISTING = "https://www.linkedin.com/jobs/view/4499876264"


def by_key(routes):
    return {option["key"]: option for option in routes["options"]}


def test_a_referral_opens_as_saved_and_choosing_its_cleaned_link_warns():
    routes = outbound_routes(REFERRAL)
    assert routes["link"] == REFERRAL
    assert by_key(routes)["saved"]["default"] is True
    cleaned = by_key(routes)["cleaned"]
    assert (cleaned["url"], cleaned["removes"], cleaned["strips_referral"]) == (DREAMGROUP, ["coref"], True)


def test_a_board_tag_is_removed_by_default_and_warns_about_nothing():
    url = PAN_WORKDAY + "?source=LinkedIn"
    routes = outbound_routes(url)
    assert routes["link"] == PAN_WORKDAY
    saved = by_key(routes)["saved"]
    assert (saved["url"], saved["strips_referral"]) == (url, False)


def test_a_verified_employer_page_is_the_default_and_the_listing_stays_an_option():
    routes = outbound_routes(LISTING, PAN_WORKDAY + "?source=LinkedIn")
    assert routes["link"] == PAN_WORKDAY
    assert [option["key"] for option in routes["options"]] == ["employer", "saved"]


def test_a_referral_listing_stays_the_default_even_with_an_employer_page():
    routes = outbound_routes(REFERRAL, PAN_WORKDAY)
    assert routes["link"] == REFERRAL
    assert by_key(routes)["employer"]["default"] is False
    assert by_key(routes)["employer"]["strips_referral"] is True
    assert by_key(routes)["employer"]["referral"] == ["coref"]


def test_a_referral_on_the_employer_page_is_kept_there_too():
    employer_url = "https://jobs.example.com/apply?coref=1.2.abc"
    routes = outbound_routes(LISTING, employer_url)
    assert routes["link"] == employer_url
    assert by_key(routes)["employer"]["strips_referral"] is False
    assert by_key(routes)["saved"]["strips_referral"] is True


def test_a_referral_named_by_its_value_counts_and_its_cleaned_link_warns():
    url = "https://careers.example.com/job/7?utm_source=employee_referral"
    assert referral_params(url) == ["utm_source"]
    routes = outbound_routes(url)
    assert routes["link"] == url
    assert by_key(routes)["cleaned"]["strips_referral"] is True


@pytest.mark.parametrize("url", [
    "https://careers.example.com/job/7?utm_source=li&utm_medium=social&gclid=x",
    "https://boards.greenhouse.io/acme/jobs/4012345?gh_src=abc",
    "https://www.linkedin.com/jobs/view/1?trk=public_jobs&refId=abc",
    "https://careers.example.com/job/7?ref=newsletter",
])
def test_board_and_ad_tags_are_not_referrals(url):
    assert referral_params(url) == []
    routes = outbound_routes(url)
    assert routes["link"] == clean_outbound_url(url)
    assert not any(option["strips_referral"] for option in routes["options"])


@pytest.mark.parametrize("url, names", [
    (REFERRAL, ["coref"]),
    ("https://x.example/j?referral=1", ["referral"]),
    ("https://x.example/j?Referrer=ana", ["referrer"]),
    ("https://x.example/j?source=Employee%20Referral", ["source"]),
    ("https://x.example/j", []),
    ("mailto:jobs@example.com?subject=referral", []),
])
def test_referral_parameters(url, names):
    assert referral_params(url) == names


def test_a_plain_link_has_one_choice_and_nothing_to_warn_about():
    assert outbound_routes(DREAMGROUP) == {"link": DREAMGROUP, "options": [
        {"key": "saved", "url": DREAMGROUP, "removes": [], "referral": [], "strips_referral": False, "default": True},
    ]}


def test_a_warning_names_only_the_referral_parameters_it_removes():
    url = "https://careers.example.com/job/7?utm_source=employee_referral&utm_medium=social"
    cleaned = by_key(outbound_routes(url))["cleaned"]
    assert cleaned["removes"] == ["utm_source", "utm_medium"]
    assert cleaned["referral"] == ["utm_source"]


def test_no_links_no_choices():
    assert outbound_routes(None, None) == {"link": None, "options": []}


def test_the_job_payload_serves_the_default_link_and_its_choices():
    from backend.api.routes_jobs import _job_to_dict

    out = _job_to_dict(Job(url=REFERRAL, apply_url=None))
    assert out["link"] == REFERRAL
    assert out["url"] == DREAMGROUP
    assert out["link_referral"] is True
    assert {option["key"] for option in out["link_options"]} == {"saved", "cleaned"}
