"""An error page is never the posting in the prep handover."""
from backend.tests.r4_support import client, make_job  # noqa: F401, F811

COMEET = "https://www.comeet.com/jobs/vastdata/43.001/senior-infrastructure-developer/58.D1A"
SHELL = ("Spark Hire Recruit Jobs An error occured. Please try again {{company.name}} "
         "Thanks for your interest in {{company.name}}. {{ position.name }} {{field.name}}")


def _application(db, job):
    from backend.models.db import Application
    app = Application(job_id=job.id, status="interview")
    db.add(app)
    db.commit()
    db.refresh(app)
    return app


def test_prep_says_so_when_the_only_posting_text_is_an_error_page(client, test_db):
    applied = make_job(test_db, company="Comeet", status="applied", url=COMEET, description=SHELL,
                       title="Job opportunity: Senior Infrastructure Developer at VAST Data")
    app = _application(test_db, applied)
    text = client.get(f"/api/applications/{app.id}/prep").json()["text"]
    assert "[no posting text was captured]" in text
    assert "An error occured" not in text
