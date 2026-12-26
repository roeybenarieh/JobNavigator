"""GET /api/jobs?exclude_application_status= hides the jobs at companies with an application in one of
the picked statuses, and GET /api/jobs/facets counts each status the same way."""
from backend.tests.r4_support import client  # noqa: F401 (fixture)


def _seed_first_run(db):
    from backend.models.db import Setting
    db.add(Setting(key="dashboard_api_key", value=""))
    db.commit()


def _seed(db):
    """One new job per company. Each application sits on an older job at its company: Acme
    applied, Beta Corp interviewed, Gamma Inc was rejected, and Audible (an alias of Amazon)
    got an offer. Delta Labs has no application."""
    from backend.models.db import Application, Company, Job

    def add(ext, company, title, status="new"):
        job = Job(external_id=ext, content_hash="h" + ext, company=company, title=title,
                  url=f"https://x.com/{ext}", status=status, source="jobspy_linkedin")
        db.add(job)
        db.flush()
        return job

    db.add(Company(name="Amazon", aliases=["Audible"]))
    add("n1", "Acme", "Product Manager")
    add("n2", "Beta Corp", "Data Analyst")
    add("n3", "Gamma Inc", "Intern")
    add("n4", "Delta Labs", "Researcher")
    add("n5", "Amazon", "Prime Engineer")
    add("n6", "Audible", "Kindle Developer")
    for ext, company, status in (("a1", "Acme", "applied"), ("a2", "Beta Corp", "interview"),
                                 ("a3", "Gamma Inc", "rejected"), ("a4", "Audible", "offer")):
        db.add(Application(job_id=add(ext, company, "Old role", status="applied").id, status=status))
    db.commit()


def _titles(resp):
    return sorted(j["title"] for j in resp.json()["jobs"])


def _by_name(rows):
    return {r["name"]: r["count"] for r in rows}


def test_each_stage_hides_the_jobs_at_companies_with_that_application(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    assert _titles(api_client.get("/api/jobs?status=new&exclude_application_status=applied")) == [
        "Data Analyst", "Intern", "Kindle Developer", "Prime Engineer", "Researcher"]
    assert _titles(api_client.get("/api/jobs?status=new&exclude_application_status=interview")) == [
        "Intern", "Kindle Developer", "Prime Engineer", "Product Manager", "Researcher"]
    assert _titles(api_client.get("/api/jobs?status=new&exclude_application_status=rejected")) == [
        "Data Analyst", "Kindle Developer", "Prime Engineer", "Product Manager", "Researcher"]
    # the offer went to Audible, an alias of Amazon, so both Amazon jobs are hidden
    assert _titles(api_client.get("/api/jobs?status=new&exclude_application_status=offer")) == [
        "Data Analyst", "Intern", "Product Manager", "Researcher"]


def test_picked_stages_hide_together(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    assert _titles(api_client.get("/api/jobs?status=new&exclude_application_status=interview,rejected")) == [
        "Kindle Developer", "Prime Engineer", "Product Manager", "Researcher"]


def test_no_stage_picked_hides_nothing(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    assert api_client.get("/api/jobs?status=new").json()["total"] == 6
    assert api_client.get("/api/jobs?status=new&exclude_application_status=").json()["total"] == 6


def test_company_without_an_application_is_never_hidden(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    for stage in ("applied", "interview", "offer", "rejected"):
        assert "Researcher" in _titles(api_client.get(f"/api/jobs?status=new&exclude_application_status={stage}"))


def test_unknown_stage_hides_nothing(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    resp = api_client.get("/api/jobs?status=new&exclude_application_status=zzz")
    assert resp.status_code == 200
    assert resp.json()["total"] == 6


def test_job_without_a_company_is_never_hidden(api_client, test_db):
    from backend.models.db import Job
    _seed_first_run(test_db)
    _seed(test_db)
    test_db.add(Job(external_id="nc1", content_hash="hnc1", company=None, title="No Company",
                    url="https://x.com/nc", status="new", source="jobspy_linkedin"))
    test_db.commit()
    for stage in ("applied", "interview", "offer", "rejected"):
        assert "No Company" in _titles(api_client.get(f"/api/jobs?status=new&exclude_application_status={stage}"))


def test_combines_with_the_company_filter(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    assert _titles(api_client.get("/api/jobs?status=new&company=Acme&exclude_application_status=rejected")) == [
        "Product Manager"]
    assert api_client.get("/api/jobs?status=new&company=Acme&exclude_application_status=applied").json()["total"] == 0


def test_facets_keep_the_stage_counts_and_drop_the_hidden_companies(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    data = api_client.get("/api/jobs/facets?status=new").json()
    assert _by_name(data["application_statuses"]) == {"applied": 1, "interview": 1, "offer": 2, "rejected": 1}
    data = api_client.get("/api/jobs/facets?status=new&exclude_application_status=offer").json()
    # the Applications menu keeps counting every stage while one is ticked...
    assert _by_name(data["application_statuses"]) == {"applied": 1, "interview": 1, "offer": 2, "rejected": 1}
    # ...and the other menus no longer list the hidden companies
    assert _by_name(data["companies"]) == {"Acme": 1, "Beta Corp": 1, "Delta Labs": 1, "Gamma Inc": 1}


def test_each_stage_count_is_the_number_of_jobs_its_box_would_hide(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    everything = api_client.get("/api/jobs?status=new").json()["total"]
    data = api_client.get("/api/jobs/facets?status=new").json()
    for row in data["application_statuses"]:
        kept = api_client.get(f"/api/jobs?status=new&exclude_application_status={row['name']}&limit=0").json()["total"]
        assert everything - kept == row["count"], row


def test_company_and_source_lists_follow_the_filter(api_client, test_db):
    _seed_first_run(test_db)
    _seed(test_db)
    assert api_client.get("/api/jobs/companies/list?status=new&exclude_application_status=interview").json() == [
        "Acme", "Amazon", "Delta Labs", "Gamma Inc"]
    assert api_client.get("/api/jobs/sources/list?status=new&exclude_application_status=offer").json() == [
        "jobspy_linkedin"]
    assert api_client.get("/api/jobs/verdicts/list?status=new&exclude_application_status=offer").status_code == 200


def test_another_accounts_applications_hide_nothing(client, test_db):
    """A partner account's offer never hides jobs from the owner's feed, nor changes its counts."""
    from backend.accounts.context import use_account
    from backend.models.db import Account, Application, Job
    _seed(test_db)
    partner = Account(name="Partner", role="member")
    test_db.add(partner)
    test_db.commit()
    with use_account(partner.id):
        job = Job(external_id="p1", content_hash="hp1", company="Delta Labs", title="Partner Role",
                  url="https://x.com/p1", status="applied", source="jobspy_linkedin")
        test_db.add(job)
        test_db.flush()
        test_db.add(Application(job_id=job.id, status="offer"))
        test_db.commit()
    assert _titles(client.get("/api/jobs?status=new&exclude_application_status=offer")) == [
        "Data Analyst", "Intern", "Product Manager", "Researcher"]
    data = client.get("/api/jobs/facets?status=new").json()
    assert _by_name(data["application_statuses"]) == {"applied": 1, "interview": 1, "offer": 2, "rejected": 1}
