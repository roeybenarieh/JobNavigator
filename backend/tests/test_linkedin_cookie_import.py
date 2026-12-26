"""Import the LinkedIn login (li_at) from the user's browser, through the Navigator extension:
POST /api/linkedin/session/cookie writes the main session's jar. Main account only; the value is
never logged or echoed back."""
import json
import os
import stat

import pytest

from backend import refresh_linkedin_session as rls
from backend.models.db import Setting

VALID = "AQEDAS" + "x" * 120
JSID = '"ajax:1234567890123456789"'


def _set(db, **values):
    for key, value in values.items():
        db.add(Setting(key=key, value=value))
    db.commit()


@pytest.fixture
def jars(tmp_path, monkeypatch):
    from backend.accounts import credentials as C
    monkeypatch.setattr(C, "LI_PERSONAL_OWNER", str(tmp_path / "linkedin_cookies.json"))
    monkeypatch.setattr(C, "LI_PERSONAL_LEGACY", str(tmp_path / "legacy_cookies.json"))
    monkeypatch.setattr(C, "LI_EXTENSION_OWNER", str(tmp_path / "li_cookies.json"))
    for which in (rls.MOCK, rls.MAIN):
        rls.state(which).update(phase="idle", detail="")
    return tmp_path


def _post(api_client, body, which="main"):
    return api_client.post(f"/api/linkedin/session/cookie?which={which}", json=body)


def _read_jar(path):
    with open(path) as f:
        return json.load(f)


def test_import_writes_the_jar_with_li_at(test_db, api_client, jars):
    _set(test_db, dashboard_api_key="")
    r = _post(api_client, {"li_at": VALID, "jsessionid": JSID})
    assert r.status_code == 200, r.text
    cookies = {c["name"]: c for c in _read_jar(rls.jar(rls.MAIN))}
    assert set(cookies) == {"li_at", "JSESSIONID"}
    li = cookies["li_at"]
    assert li["value"] == VALID and li["domain"] == ".www.linkedin.com" and li["path"] == "/"
    assert li["secure"] is True and li["httpOnly"] is True and li["sameSite"] == "None"
    assert cookies["JSESSIONID"]["value"] == "ajax:1234567890123456789"
    assert cookies["JSESSIONID"]["httpOnly"] is False
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(rls.jar(rls.MAIN)).st_mode) == 0o600
    assert not [p for p in os.listdir(jars) if p.endswith(".tmp")]


def test_import_without_jsessionid_writes_li_at_only(test_db, api_client, jars):
    _set(test_db, dashboard_api_key="")
    assert _post(api_client, {"li_at": VALID}).status_code == 200
    assert [c["name"] for c in _read_jar(rls.jar(rls.MAIN))] == ["li_at"]


def test_import_records_the_sign_in_and_reports_the_session(test_db, api_client, jars):
    _set(test_db, dashboard_api_key="", linkedin_email="me@x.io")
    body = _post(api_client, {"li_at": VALID}).json()
    assert rls.signed_in_as(rls.MAIN) == {"account": "main", "email": "me@x.io"}
    assert body["which"] == "main" and body["exists"] is True and body["phase"] == "ok"
    assert body["status"] == "ok" and body["summary"] == "Signed in today."
    assert body["detail"] == "Imported from your browser."
    assert body["signed_in_as"] == "me@x.io"
    assert rls.state(rls.MAIN)["phase"] == "ok"


def test_import_without_an_email_still_records_it(test_db, api_client, jars):
    _set(test_db, dashboard_api_key="")
    assert _post(api_client, {"li_at": VALID}).status_code == 200
    assert rls.signed_in_as(rls.MAIN)["email"] == "imported from browser"


def test_surrounding_quotes_and_whitespace_are_dropped(test_db, api_client, jars):
    _set(test_db, dashboard_api_key="")
    assert _post(api_client, {"li_at": f'  "{VALID}"  '}).status_code == 200
    assert _read_jar(rls.jar(rls.MAIN))[0]["value"] == VALID


def test_the_mock_session_is_refused(test_db, api_client, jars):
    _set(test_db, dashboard_api_key="")
    r = _post(api_client, {"li_at": VALID}, which="mock")
    assert r.status_code == 400
    assert "main account only" in r.json()["detail"]
    assert not os.path.exists(rls.jar(rls.MOCK))
    assert not os.path.exists(rls.jar(rls.MAIN))


@pytest.mark.parametrize("bad", [
    "",
    "   ",
    "short",
    "AQEDAS with spaces in it padding",
    "AQEDAS\ntab\tinside" + "x" * 30,
    "x" * 2049,
])
def test_garbage_li_at_is_refused(test_db, api_client, jars, bad):
    _set(test_db, dashboard_api_key="")
    r = _post(api_client, {"li_at": bad})
    assert r.status_code == 400, r.text
    assert not os.path.exists(rls.jar(rls.MAIN))


def test_a_bad_jsessionid_is_refused_and_writes_nothing(test_db, api_client, jars):
    _set(test_db, dashboard_api_key="")
    assert _post(api_client, {"li_at": VALID, "jsessionid": "no"}).status_code == 400
    assert not os.path.exists(rls.jar(rls.MAIN))


def test_the_value_never_reaches_the_logs_or_the_response(test_db, api_client, jars, caplog, monkeypatch):
    import logging
    _set(test_db, dashboard_api_key="")
    caplog.set_level(logging.DEBUG)
    r = _post(api_client, {"li_at": VALID, "jsessionid": JSID})
    assert r.status_code == 200
    assert VALID not in r.text and "ajax:1234567890123456789" not in r.text
    assert VALID not in caplog.text and "ajax:1234567890123456789" not in caplog.text
    bad = _post(api_client, {"li_at": "AQEDAS bad" + VALID[10:]})
    assert bad.status_code == 400
    assert VALID[10:] not in bad.text and VALID[10:] not in caplog.text


def test_a_member_on_inherit_without_the_owner_unlock_is_refused(test_db, api_client, jars, monkeypatch):
    from backend.api import routes_linkedin as rl
    from backend.accounts import context
    _set(test_db, dashboard_api_key="")
    monkeypatch.setattr(rl, "_shared_from_owner", lambda: True)
    monkeypatch.setattr(context, "is_owner_unlocked", lambda: False)
    r = _post(api_client, {"li_at": VALID})
    assert r.status_code == 403
    assert not os.path.exists(rls.jar(rls.MAIN))


def test_a_member_on_inherit_with_the_owner_unlock_may_import(test_db, api_client, jars, monkeypatch):
    from backend.api import routes_linkedin as rl
    from backend.accounts import context
    _set(test_db, dashboard_api_key="")
    monkeypatch.setattr(rl, "_shared_from_owner", lambda: True)
    monkeypatch.setattr(context, "is_owner_unlocked", lambda: True)
    assert _post(api_client, {"li_at": VALID}).status_code == 200
    assert os.path.exists(rls.jar(rls.MAIN))
