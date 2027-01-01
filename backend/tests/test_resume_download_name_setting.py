from types import SimpleNamespace

from backend.accounts.settings import put_setting
from backend.api.routes_resumes import _resume_download_name


def _resume():
    return SimpleNamespace(name="Backend Software Engineer", json_data={"header": {"name": "Roey Ben Arieh"}}, job_id=None)


def test_download_name_is_generated_when_the_setting_is_empty(test_db):
    assert _resume_download_name(test_db, _resume()) == "RoeyBenArieh_BackendSoftwareEngineer_Resume"


def test_download_name_uses_the_static_setting(test_db):
    put_setting(test_db, "resume_download_name", "RoeyBenArieh_Resume")
    test_db.commit()
    assert _resume_download_name(test_db, _resume()) == "RoeyBenArieh_Resume"


def test_resume_editor_receives_the_sanitized_download_stem_after_edits(api_client, test_db):
    from backend.models.db import Setting

    test_db.add(Setting(key="dashboard_api_key", value=""))
    test_db.commit()
    created = api_client.post("/api/resumes", json={
        "name": "Base/CV",
        "json_data": {"header": {"name": "José"}},
    })
    assert created.status_code == 201
    url = f"/api/resumes/{created.json()['id']}"
    assert api_client.get(url).json()["download_stem"] == "José_Base_CV_Resume"

    saved = api_client.patch(url, json={"name": "Updated CV"})
    assert saved.status_code == 200
    assert saved.json()["download_stem"] == "José_UpdatedCV_Resume"
