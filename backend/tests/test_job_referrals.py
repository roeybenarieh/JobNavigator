"""Referral progress belongs to a job, independently of its application."""
from backend.models.db import Job, Application


def _job(db):
    job = Job(external_id="referral-test", company="Acme", title="Engineer",
              url="https://example.com/jobs/1", status="new")
    db.add(job)
    db.commit()
    return job


def test_referral_round_trip_and_filter(api_client, test_db):
    job = _job(test_db)
    url = f"/api/jobs/{job.id}/referral"
    link = "https://example.com/jobs/1?gh_src=AbC%2F123&x=1&x=2#apply"
    assert api_client.get(url).json()["status"] == "not_started"
    response = api_client.patch(url, json={
        "status": "link_received", "link": link,
        "contacts": [{"name": "Alex", "url": "https://www.linkedin.com/in/alex/"}],
        "notes": "Asked about the role",
    })
    assert response.status_code == 200
    assert response.json()["link"] == link
    assert api_client.patch(url, json={"notes": "Waiting"}).json()["link"] == link
    listing = api_client.get("/api/jobs", params={"referral_status": "link_received"}).json()
    assert [j["id"] for j in listing["jobs"]] == [str(job.id)]
    assert listing["jobs"][0]["referral_status"] == "link_received"
    assert link not in str(listing)
    test_db.refresh(job)
    assert job.status == "new"
    assert test_db.query(Application).count() == 0


def test_referral_rejects_unsafe_or_invalid_input(api_client, test_db):
    job = _job(test_db)
    url = f"/api/jobs/{job.id}/referral"
    for body in ({"link": "javascript:alert(1)"}, {"status": "applied"},
                 {"contacts": [{"name": "A", "url": "data:text/html,x"}]},
                 {"notes": "x" * 10001}, {"unknown": "value"}):
        assert api_client.patch(url, json=body).status_code == 422
    assert api_client.get(url).json()["status"] == "not_started"
