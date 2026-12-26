"""MT-19 · Gmail per account, with an app password over IMAP.

A is the owner, B a member. No live Google: the IMAP server is the Gmail fake (gmail_support).
Covers connecting (input checks, a refused or unreachable server stores nothing, the spaces
Google shows removed), per-account storage (a member never reads the owner's credentials),
status (incl. expired), disconnect, redaction and export, and the poller: each account signs
in with its own password and keeps its own processed ids; a refused password marks only that
account expired.
"""
import io
import json
import zipfile

import pytest

import backend.email_monitor.gmail_auth as ga
import backend.email_monitor.gmail_client as gc
from backend.accounts.context import unscoped, use_account
from backend.email_monitor import gmail_imap
from backend.models.db import Account, JobRun, Setting
from backend.tests.gmail_support import gmail, message  # noqa: F401 (fixture)
from backend.tests.r4_support import client  # noqa: F401 (fixture)

OWNER = "owner@gmail.com"
OWNER_PW = "ownerapppassword"          # 16 letters, as Google issues them
MEMBER = "member@gmail.com"
MEMBER_PW = "memberapppasswd"


@pytest.fixture
def accounts(test_db):
    a = test_db.query(Account).filter(Account.role == "owner").one()
    b = Account(name="Partner", role="member")
    test_db.add(b)
    test_db.commit()
    return a.id, b.id


@pytest.fixture
def auto_replies(monkeypatch):
    """Every message is an auto-reply: processed and labelled, no LLM, no application change."""
    monkeypatch.setattr(gc, "classify_email", lambda s, b: {"classification": "auto_reply", "confidence": 1.0})


@pytest.fixture(autouse=True)
def _jobs_idle():
    import backend.job_monitor as jm
    jm._running.clear()
    yield
    jm._running.clear()


def _row(db, key, account_id=None):
    with unscoped():
        db.expire_all()
        q = db.query(Setting).filter(Setting.key == key)
        q = q.filter(Setting.account_id.is_(None)) if account_id is None else q.filter(Setting.account_id == account_id)
        return q.first()


def _put(db, key, value, account_id=None):
    from backend.accounts.settings import put_setting
    put_setting(db, key, value, account_id=account_id)
    db.commit()


def _as(client, account):
    client.headers["X-Test-Act-As"] = str(account)


def _connect(client, address, password):
    return client.post("/api/gmail/connect", json={"address": address, "app_password": password})


def _processed(db, account_id=None):
    row = _row(db, "gmail_processed_ids", account_id)
    return set(json.loads(row.value)) if row and row.value else set()


# ── connect ──────────────────────────────────────────────────────────────────

def test_connect_stores_the_owners_address_and_password_in_the_install_row(client, test_db, accounts, gmail):
    _a, b = accounts
    gmail.add_account(OWNER, OWNER_PW)
    r = _connect(client, OWNER, OWNER_PW)
    assert r.status_code == 200 and r.json() == {"status": "connected", "address": OWNER}
    assert _row(test_db, ga.PASSWORD_KEY).value == OWNER_PW
    assert _row(test_db, ga.ADDRESS_KEY).value == OWNER
    assert _row(test_db, ga.PASSWORD_KEY, b) is None


def test_connect_stores_a_members_credentials_in_its_own_row(client, test_db, accounts, gmail):
    a, b = accounts
    gmail.add_account(OWNER, OWNER_PW)
    gmail.add_account(MEMBER, MEMBER_PW)
    _put(test_db, ga.PASSWORD_KEY, OWNER_PW)
    _as(client, b)
    assert _connect(client, MEMBER, MEMBER_PW).status_code == 200
    assert _row(test_db, ga.PASSWORD_KEY, b).value == MEMBER_PW
    assert _row(test_db, ga.PASSWORD_KEY).value == OWNER_PW


def test_connect_removes_the_spaces_google_shows_in_an_app_password(client, test_db, accounts, gmail):
    gmail.add_account(OWNER, OWNER_PW)
    assert _connect(client, OWNER, "owner app password").status_code == 200
    assert _row(test_db, ga.PASSWORD_KEY).value == OWNER_PW


def test_connect_with_a_refused_password_stores_nothing(client, test_db, accounts, gmail):
    gmail.add_account(OWNER, OWNER_PW)
    r = _connect(client, OWNER, "not-the-password")
    assert r.status_code == 400
    assert r.json()["detail"] == "login_rejected" and "AUTHENTICATIONFAILED" in r.json()["message"]
    assert _row(test_db, ga.PASSWORD_KEY) is None and _row(test_db, ga.ADDRESS_KEY) is None


def test_connect_when_google_is_unreachable_stores_nothing(client, test_db, accounts, gmail):
    gmail.add_account(OWNER, OWNER_PW)
    gmail.unreachable = True
    r = _connect(client, OWNER, OWNER_PW)
    assert r.status_code == 502 and r.json()["detail"] == "imap_unreachable"
    assert _row(test_db, ga.PASSWORD_KEY) is None


@pytest.mark.parametrize("address,password,reason", [
    ("not-an-address", OWNER_PW, "invalid_address"),
    ("", OWNER_PW, "invalid_address"),
    (OWNER, "   ", "missing_app_password"),
])
def test_connect_checks_the_input_before_signing_in(client, test_db, accounts, gmail, address, password, reason):
    gmail.add_account(OWNER, OWNER_PW)
    r = _connect(client, address, password)
    assert r.status_code == 400 and r.json()["detail"] == reason
    assert not any(entry[0] == "LOGIN" for entry in gmail.log)


def test_connect_clears_an_expired_marker_and_the_old_oauth_token(client, test_db, accounts, gmail):
    gmail.add_account(OWNER, OWNER_PW)
    _put(test_db, ga.PASSWORD_KEY, "an-old-password")
    _put(test_db, ga.STATUS_KEY, f"expired:{ga.fingerprint('an-old-password')}")
    _put(test_db, ga.LEGACY_TOKEN_KEY, "1//an-old-oauth-token")
    assert _connect(client, OWNER, OWNER_PW).status_code == 200
    assert _row(test_db, ga.STATUS_KEY).value == ""
    assert _row(test_db, ga.LEGACY_TOKEN_KEY).value == ""


# ── status, disconnect, storage ──────────────────────────────────────────────

def test_status_per_account_and_the_marker_applies_to_one_password_only(client, test_db, accounts, gmail):
    a, b = accounts
    gmail.add_account(MEMBER, MEMBER_PW)
    assert client.get("/api/gmail/status").json() == {"status": "none", "address": None}
    _as(client, b)
    assert _connect(client, MEMBER, MEMBER_PW).status_code == 200
    assert client.get("/api/gmail/status").json() == {"status": "connected", "address": MEMBER}
    _put(test_db, ga.STATUS_KEY, f"expired:{ga.fingerprint(MEMBER_PW)}", b)
    assert client.get("/api/gmail/status").json()["status"] == "expired"
    _put(test_db, ga.PASSWORD_KEY, "a-new-app-password", b)
    assert client.get("/api/gmail/status").json()["status"] == "connected"
    _as(client, a)
    assert client.get("/api/gmail/status").json()["status"] == "none"


def test_the_status_never_carries_the_password(client, test_db, accounts, gmail):
    gmail.add_account(OWNER, OWNER_PW)
    _connect(client, OWNER, OWNER_PW)
    assert OWNER_PW not in client.get("/api/gmail/status").text


def test_disconnect_clears_only_the_callers_credentials(client, test_db, accounts):
    a, b = accounts
    _put(test_db, ga.ADDRESS_KEY, OWNER)
    _put(test_db, ga.PASSWORD_KEY, OWNER_PW)
    _put(test_db, ga.ADDRESS_KEY, MEMBER, b)
    _put(test_db, ga.PASSWORD_KEY, MEMBER_PW, b)
    _as(client, b)
    r = client.post("/api/gmail/disconnect")
    assert r.status_code == 200 and r.json() == {"status": "none", "address": None}
    assert _row(test_db, ga.PASSWORD_KEY, b).value == ""
    assert _row(test_db, ga.PASSWORD_KEY).value == OWNER_PW


def test_a_member_never_reads_the_owners_credentials(test_db, accounts):
    a, b = accounts
    _put(test_db, ga.ADDRESS_KEY, OWNER)
    _put(test_db, ga.PASSWORD_KEY, OWNER_PW)
    with use_account(b):
        assert ga.credentials(test_db) == ("", "")
    with use_account(a):
        assert ga.credentials(test_db) == (OWNER, OWNER_PW)


def test_settings_redact_the_app_password_and_never_serve_the_marker(client, test_db, accounts):
    _put(test_db, ga.PASSWORD_KEY, OWNER_PW)
    _put(test_db, ga.STATUS_KEY, "expired:abc")
    data = client.get("/api/settings").json()
    assert data[ga.PASSWORD_KEY] == "•" * 6
    assert ga.STATUS_KEY not in data
    assert client.patch("/api/settings", json={ga.PASSWORD_KEY: "x"}).status_code == 400
    assert client.patch("/api/settings", json={ga.STATUS_KEY: ""}).status_code == 400


def test_export_redacts_the_members_app_password(test_db, accounts):
    from backend.accounts import admin
    a, b = accounts
    _put(test_db, ga.PASSWORD_KEY, MEMBER_PW, b)
    _put(test_db, ga.STATUS_KEY, "expired:x", b)
    buf = admin.build_export(test_db, b, a)
    raw = buf.read()
    buf.close()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        text = z.read("settings.json").decode()
    assert MEMBER_PW not in text and ga.STATUS_KEY not in text


# ── poller ───────────────────────────────────────────────────────────────────

def test_gmail_account_ids_are_the_owner_plus_connected_members(test_db, accounts):
    from backend.accounts.background import gmail_account_ids
    a, b = accounts
    c = Account(name="Third", role="member")
    d = Account(name="Fourth", role="member")
    test_db.add_all([c, d])
    test_db.commit()
    assert gmail_account_ids() == [a]
    _put(test_db, ga.PASSWORD_KEY, MEMBER_PW, b)
    _put(test_db, ga.PASSWORD_KEY, "third-app-password", c.id)
    _put(test_db, ga.STATUS_KEY, f"expired:{ga.fingerprint('third-app-password')}", c.id)
    _put(test_db, ga.PASSWORD_KEY, "", d.id)
    assert gmail_account_ids() == [a, b]


@pytest.mark.asyncio
async def test_each_account_signs_in_with_its_own_password(test_db, accounts, gmail, auto_replies):
    from backend.scheduler import run_email_check
    a, b = accounts
    gmail.add_account(OWNER, OWNER_PW, [message("18c0000000000001"), message("18c0000000000002")])
    gmail.add_account(MEMBER, MEMBER_PW, [message("18c0000000000009")])
    _put(test_db, ga.ADDRESS_KEY, OWNER)
    _put(test_db, ga.PASSWORD_KEY, OWNER_PW)
    _put(test_db, ga.ADDRESS_KEY, MEMBER, b)
    _put(test_db, ga.PASSWORD_KEY, MEMBER_PW, b)

    await run_email_check()

    assert {e[1] for e in gmail.log if e[0] == "LOGIN"} == {OWNER, MEMBER}
    assert _processed(test_db) == {"18c0000000000001", "18c0000000000002"}
    assert _processed(test_db, b) == {"18c0000000000009"}
    with unscoped():
        test_db.expire_all()
        runs = {r.account_id: r.status for r in test_db.query(JobRun).filter(JobRun.job_type == "email_check").all()}
    assert runs == {a: "completed", b: "completed"}


@pytest.mark.asyncio
async def test_a_refused_password_marks_only_that_account_expired(test_db, accounts, gmail, auto_replies):
    from backend.scheduler import run_email_check
    a, b = accounts
    gmail.add_account(MEMBER, MEMBER_PW, [message("18c0000000000005")])
    _put(test_db, ga.ADDRESS_KEY, OWNER)
    _put(test_db, ga.PASSWORD_KEY, "a-password-google-no-longer-accepts")
    _put(test_db, ga.ADDRESS_KEY, MEMBER, b)
    _put(test_db, ga.PASSWORD_KEY, MEMBER_PW, b)

    await run_email_check()

    assert _row(test_db, ga.STATUS_KEY).value == f"expired:{ga.fingerprint('a-password-google-no-longer-accepts')}"
    assert _row(test_db, ga.STATUS_KEY, b) is None
    assert _processed(test_db, b) == {"18c0000000000005"} and _processed(test_db) == set()
    with use_account(a):
        assert ga.status(test_db)["status"] == "expired"
    with use_account(b):
        assert ga.status(test_db)["status"] == "connected"

    gmail.log.clear()
    await run_email_check()
    assert {e[1] for e in gmail.log if e[0] == "LOGIN"} == {MEMBER}


@pytest.mark.asyncio
async def test_an_owner_without_a_password_is_not_signed_in_to(test_db, accounts, gmail, auto_replies):
    from backend.scheduler import run_email_check
    await run_email_check()
    assert not any(entry[0] == "LOGIN" for entry in gmail.log)


@pytest.mark.asyncio
async def test_a_network_failure_marks_the_run_failed(test_db, accounts, gmail, auto_replies):
    from backend.scheduler import run_email_check
    gmail.add_account(OWNER, OWNER_PW)
    gmail.unreachable = True
    _put(test_db, ga.ADDRESS_KEY, OWNER)
    _put(test_db, ga.PASSWORD_KEY, OWNER_PW)
    with pytest.raises(gmail_imap.Unreachable):
        await run_email_check()
    test_db.expire_all()
    row = test_db.query(JobRun).filter(JobRun.job_type == "email_check").first()
    assert row.status == "failed" and "gmail unreachable" in (row.error or "")
