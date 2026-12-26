"""Outbound job links: the parameters that say where a candidate came from are removed from every
link the dashboard opens (urls.clean_outbound_url). The stored links keep them, and the extension
is told which applicant system's cookies to clear (urls.outbound_tracking)."""
import pytest

from backend.models.db import Job
from backend.scraper._shared.dedup import make_content_hash, make_external_id
from backend.scraper._shared.link_kinds import job_link
from backend.scraper._shared.urls import clean_outbound_url, outbound_tracking

DREAMGROUP = "https://dreamgroup.com/comeet-positions/senior-backend-engineer-detection-0336d"
PAN_WORKDAY = (
    "https://paloaltonetworks.wd5.myworkdayjobs.com/panwexternalcareers/job/Office---Israel---Tel-Aviv/"
    "Senior-Principal-Backend-Engineer---Cortex-Platform-and-Application_JR-023719/apply"
)


@pytest.mark.parametrize("url, expected", [
    (DREAMGROUP + "?coref=1.11.pCE_1911", DREAMGROUP),
    (PAN_WORKDAY + "?source=LinkedIn", PAN_WORKDAY),
    ("https://www.comeet.com/jobs/blockaid/69.00B?coref=1.10.rF3_02E&t=1789560621350",
     "https://www.comeet.com/jobs/blockaid/69.00B"),
    ("https://boards.greenhouse.io/acme/jobs/4012345?gh_src=abc123",
     "https://boards.greenhouse.io/acme/jobs/4012345"),
    ("https://jobs.lever.co/acme/1cafb489?lever-origin=applied&lever-source%5B%5D=Job%20Board",
     "https://jobs.lever.co/acme/1cafb489"),
    ("https://acme.recruitee.com/o/job?source=Indeed", "https://acme.recruitee.com/o/job"),
    ("https://careers.example.com/job/7?utm_source=li&utm_medium=social&gclid=x&ref=newsletter",
     "https://careers.example.com/job/7"),
    ("https://www.linkedin.com/jobs/view/4499876264?trk=public_jobs&refId=abc&currentJobId=4499876264",
     "https://www.linkedin.com/jobs/view/4499876264?currentJobId=4499876264"),
    ("https://www.indeed.com/viewjob?jk=0362e90102d8ac2c&from=serp&vjs=3",
     "https://www.indeed.com/viewjob?jk=0362e90102d8ac2c"),
])
def test_tracking_is_removed_and_the_posting_is_kept(url, expected):
    assert clean_outbound_url(url) == expected


@pytest.mark.parametrize("url", [
    "https://boards.greenhouse.io/embed/job_app?for=twitch&token=8843932002",
    "https://company.com/jobs?gh_jid=12345",
    "https://company.com/apply?lang=en&b=1%20x&a=2+y",
    "mailto:jobs@example.com?subject=utm_source",
    "https://company.com/job",
])
def test_links_without_tracking_come_back_unchanged(url):
    assert clean_outbound_url(url) == url


def test_source_is_a_tag_only_on_the_boards_that_use_it_for_one():
    url = "https://boards.greenhouse.io/acme/jobs/4012345?gh_src=x&source=y"
    assert clean_outbound_url(url) == "https://boards.greenhouse.io/acme/jobs/4012345?source=y"


def test_order_encoding_and_fragment_of_the_remaining_parameters_are_kept():
    url = "https://company.com/job/9?b=1%20x&utm_source=li&a=2+y&gh_src=q#apply"
    assert clean_outbound_url(url) == "https://company.com/job/9?b=1%20x&a=2+y#apply"


def test_a_link_that_is_only_tracking_loses_its_question_mark():
    assert clean_outbound_url("https://company.com/job/9?coref=1.11.p9B_00E") == "https://company.com/job/9"


def test_empty_links_pass_through():
    assert clean_outbound_url(None) is None
    assert clean_outbound_url("") == ""


@pytest.mark.parametrize("url, tags", [
    (DREAMGROUP + "?coref=1.11.pCE_1911", ["comeet"]),
    (PAN_WORKDAY + "?source=LinkedIn", ["workday"]),
    ("https://boards.greenhouse.io/acme/jobs/4012345?gh_src=x&source=y", ["greenhouse"]),
    ("https://www.linkedin.com/jobs/view/1?trk=public_jobs", ["linkedin"]),
    ("https://careers.example.com/job/7?utm_source=li", []),
    (DREAMGROUP, []),
])
def test_the_source_tags_name_the_applicant_system(url, tags):
    assert outbound_tracking(url) == tags


def test_job_link_is_the_clean_employer_link_and_the_stored_url_keeps_its_tag():
    job = Job(url=DREAMGROUP + "?coref=1.11.pCE_1911", apply_url=None)
    assert job_link(job) == DREAMGROUP
    assert job.url == DREAMGROUP + "?coref=1.11.pCE_1911"


def test_job_link_cleans_the_employer_link_it_prefers():
    job = Job(url="https://www.linkedin.com/jobs/view/4499876264", apply_url=PAN_WORKDAY + "?source=LinkedIn")
    assert job_link(job) == PAN_WORKDAY


def test_the_api_serves_clean_links_and_the_tags_for_the_extension():
    from backend.api.routes_jobs import _job_to_dict

    job = Job(url=DREAMGROUP + "?coref=1.11.pCE_1911", apply_url=PAN_WORKDAY + "?source=LinkedIn")
    out = _job_to_dict(job)
    assert out["link"] == DREAMGROUP + "?coref=1.11.pCE_1911"   # a referral opens as saved
    assert out["apply_url"] == PAN_WORKDAY
    assert out["url"] == DREAMGROUP
    assert out["link_tracking"] == ["comeet"]  # matches the referral link selected by default
    assert job.url == DREAMGROUP + "?coref=1.11.pCE_1911"
    assert job.apply_url == PAN_WORKDAY + "?source=LinkedIn"


def _job(db, url, source="direct", company="Acme", title="Product Manager"):
    job = Job(external_id=make_external_id(company, title, url), content_hash=make_content_hash(company, title),
              company=company, title=title, url=url, source=source, status="new", seen=False, saved=False)
    db.add(job)
    db.commit()
    return job


def test_the_other_listings_of_a_posting_are_served_without_their_tracking(test_db):
    from backend.api.routes_jobs import _also_on

    original = _job(test_db, "https://dreamgroup.com/jobs/detection")
    listing = _job(test_db, "https://www.linkedin.com/jobs/view/1?currentJobId=1&trk=public_jobs",
                   source="jobspy_linkedin")
    listing.duplicate_of = original.id
    listing.status = "ignored"
    test_db.commit()

    found = _also_on(test_db, [original.id])
    assert found[original.id] == [{
        "source": "jobspy_linkedin",
        "url": "https://www.linkedin.com/jobs/view/1?currentJobId=1",
        "location": None,
    }]
