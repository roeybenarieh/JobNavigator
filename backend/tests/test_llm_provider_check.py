"""Settings provider checks use the caller's saved model and subscription login."""
import pytest

from backend.analyzer import llm_client
from backend.models.db import Account, SectionPolicy, Setting
from backend.tests.r4_support import client, set_setting  # noqa: F401


@pytest.mark.parametrize("provider", ["codex_cli", "claude_code"])
def test_check_calls_the_saved_provider_without_fallback(client, test_db, monkeypatch, provider):
    set_setting(test_db, "llm_provider", provider)
    set_setting(test_db, "llm_model", "saved-model")
    set_setting(test_db, "llm_effort", "low")
    set_setting(test_db, "claude_code_oauth_token", "owner-secret")
    set_setting(test_db, "llm_fallback_provider", "openai")
    set_setting(test_db, "llm_fallback_model", "fallback-model")
    calls = []

    async def complete(provider, prompt, system, model, max_tokens, **kwargs):
        calls.append((provider, model, kwargs))
        return {"text": "OK", "usage": {}}

    monkeypatch.setattr(llm_client.runner_client, "complete", complete)
    response = client.post(f"/api/llm/providers/{provider}/check")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True, "provider": provider, "model": "saved-model",
        "slot": "Primary", "code": "ok",
        "message": "Connection successful.",
    }
    assert len(calls) == 1
    assert calls[0][0:2] == (provider, "saved-model")
    assert calls[0][2]["account_id"] is None
    if provider == "claude_code":
        assert calls[0][2]["claude_token"] == "owner-secret"
    assert "owner-secret" not in response.text


def test_check_uses_a_saved_override_or_fallback(client, test_db, monkeypatch):
    set_setting(test_db, "llm_provider", "openai")
    set_setting(test_db, "llm_model", "other-model")
    set_setting(test_db, "cv_tailor_llm_provider", "codex_cli")
    set_setting(test_db, "cv_tailor_llm_model", "tailor-model")
    set_setting(test_db, "llm_fallback_provider", "claude_code")
    set_setting(test_db, "llm_fallback_model", "fallback-model")
    set_setting(test_db, "claude_code_oauth_token", "secret")
    calls = []

    async def complete(provider, prompt, system, model, max_tokens, **kwargs):
        calls.append((provider, model))
        return {"text": "OK", "usage": {}}

    monkeypatch.setattr(llm_client.runner_client, "complete", complete)
    fallback = client.post("/api/llm/providers/claude_code/check")
    override = client.post("/api/llm/providers/codex_cli/check")

    assert fallback.json()["slot"] == "Scoring fallback"
    assert override.json()["slot"] == "Tailoring"
    assert calls == [("claude_code", "fallback-model"), ("codex_cli", "tailor-model")]


def test_check_respects_own_and_inherited_account_credentials(client, test_db, monkeypatch):
    set_setting(test_db, "llm_provider", "claude_code")
    set_setting(test_db, "llm_model", "owner-model")
    set_setting(test_db, "claude_code_oauth_token", "owner-secret")
    member = Account(name="Member", role="member")
    test_db.add(member)
    test_db.commit()
    calls = []

    async def complete(provider, prompt, system, model, max_tokens, **kwargs):
        calls.append((model, kwargs["account_id"], kwargs["claude_token"]))
        return {"text": "OK", "usage": {}}

    monkeypatch.setattr(llm_client.runner_client, "complete", complete)
    client.headers["X-Test-Act-As"] = str(member.id)
    assert client.post("/api/llm/providers/claude_code/check").json()["ok"]

    test_db.add(SectionPolicy(account_id=member.id, section="models", mode="own"))
    for key, value in [("llm_provider", "claude_code"), ("llm_model", "member-model"),
                       ("claude_code_oauth_token", "member-secret")]:
        test_db.add(Setting(account_id=member.id, key=key, value=value))
    test_db.commit()
    assert client.post("/api/llm/providers/claude_code/check").json()["ok"]
    assert calls == [("owner-model", None, "owner-secret"),
                     ("member-model", member.id, "member-secret")]


def test_codex_check_uses_the_members_own_login(client, test_db, monkeypatch):
    member = Account(name="Member", role="member")
    test_db.add(member)
    test_db.commit()
    test_db.add(SectionPolicy(account_id=member.id, section="models", mode="own"))
    test_db.add(Setting(account_id=member.id, key="llm_provider", value="codex_cli"))
    test_db.add(Setting(account_id=member.id, key="llm_model", value="member-model"))
    test_db.commit()
    calls = []

    async def complete(provider, prompt, system, model, max_tokens, **kwargs):
        calls.append(kwargs["account_id"])
        return {"text": "OK", "usage": {}}

    monkeypatch.setattr(llm_client.runner_client, "complete", complete)
    client.headers["X-Test-Act-As"] = str(member.id)
    assert client.post("/api/llm/providers/codex_cli/check").json()["ok"]
    assert calls == [member.id]


def test_claude_member_without_own_token_never_uses_owner_token(client, test_db, monkeypatch):
    set_setting(test_db, "claude_code_oauth_token", "owner-secret")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "env-secret")
    member = Account(name="Member", role="member")
    test_db.add(member)
    test_db.commit()
    test_db.add(SectionPolicy(account_id=member.id, section="models", mode="own"))
    test_db.add(Setting(account_id=member.id, key="llm_provider", value="claude_code"))
    test_db.add(Setting(account_id=member.id, key="llm_model", value="member-model"))
    test_db.commit()
    calls = []

    async def complete(*args, **kwargs):
        calls.append((args, kwargs))
        return {"text": "OK", "usage": {}}

    monkeypatch.setattr(llm_client.runner_client, "complete", complete)
    client.headers["X-Test-Act-As"] = str(member.id)
    response = client.post("/api/llm/providers/claude_code/check")
    assert response.json()["code"] == "authentication"
    assert not calls
    assert "secret" not in response.text


@pytest.mark.parametrize(
    ("error", "code"),
    [("not logged in secret-value", "authentication"),
     ("Claude Code rejected its token secret-value", "authentication"),
     ("usage limit secret-value", "quota"),
     ("Connection to runner lost; execution outcome is unknown secret-value", "unknown_outcome"),
     ("Runner manager is unavailable secret-value", "runner"),
     ("model not found secret-value", "model"),
     ("model is not supported secret-value", "model"),
     ("model does not exist secret-value", "model"),
     ("request timed out secret-value", "timeout"),
     ("unexpected secret-value", "unknown")],
)
def test_check_reports_safe_errors_without_retry_or_fallback(client, test_db, monkeypatch, error, code):
    set_setting(test_db, "llm_provider", "codex_cli")
    set_setting(test_db, "llm_model", "saved-model")
    calls = []

    async def complete(*args, **kwargs):
        calls.append(args)
        raise RuntimeError(error)

    monkeypatch.setattr(llm_client.runner_client, "complete", complete)
    response = client.post("/api/llm/providers/codex_cli/check")

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["code"] == code
    assert "secret-value" not in response.text
    assert len(calls) == 1


def test_check_rejects_unsupported_or_unconfigured_providers(client, test_db):
    set_setting(test_db, "llm_provider", "openai")
    assert client.post("/api/llm/providers/openai/check").status_code == 400
    assert client.post("/api/llm/providers/codex_cli/check").status_code == 400


def test_check_requires_an_account(client, test_db):
    test_db.add(Account(name="Member", role="member"))
    test_db.commit()
    client.headers.pop("X-Test-Act-As")
    assert client.post("/api/llm/providers/codex_cli/check").status_code in (401, 403)
