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
