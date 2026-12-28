"""Tests for migrate_llm_settings — model-list refresh + openai_compat removal."""
import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.models.db import Setting
from backend.seed import migrate_llm_settings, DEFAULT_SETTINGS


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Setting.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    s = Session()
    yield s
    s.close()


def _default_list():
    return json.loads(DEFAULT_SETTINGS["llm_models_list"][0])


def test_stale_list_gains_defaults_and_drops_dead_provider(db):
    """A stale list gains the current defaults while unrelated entries survive."""
    stale = [
        {"provider": "claude_api", "model": "claude-sonnet-4-6"},
        {"provider": "claude_api", "model": "claude-opus-4-6"},
        {"provider": "openai_compat", "model": "anthropic/claude-sonnet-4-6"},
        {"provider": "ollama", "model": "my-local:13b"},
    ]
    db.add(Setting(key="llm_models_list", value=json.dumps(stale)))
    db.commit()

    migrate_llm_settings(db)

    result = json.loads(db.query(Setting).filter(Setting.key == "llm_models_list").first().value)
    assert not any(m["provider"] == "openai_compat" for m in result)
    assert all(d in result for d in _default_list())
    assert {"provider": "ollama", "model": "my-local:13b"} in result
    assert {"provider": "claude_api", "model": "claude-sonnet-4-6"} not in result
    assert {"provider": "claude_api", "model": "claude-opus-4-6"} not in result


def test_deleted_default_not_readded_after_seeding(db):
    """Once defaults are seeded (recorded in llm_seeded_models), deleting one keeps it gone across restarts; the migration does not resurrect it."""
    db.add(Setting(key="llm_models_list", value=json.dumps(_default_list())))
    db.commit()
    migrate_llm_settings(db)  # first run records the seen-set

    lst = json.loads(db.query(Setting).filter(Setting.key == "llm_models_list").first().value)
    victim = lst[0]
    row = db.query(Setting).filter(Setting.key == "llm_models_list").first()
    row.value = json.dumps([m for m in lst if m != victim])
    db.commit()

    migrate_llm_settings(db)  # second run must not resurrect the deleted default
    result = json.loads(db.query(Setting).filter(Setting.key == "llm_models_list").first().value)
    assert victim not in result


def test_custom_entries_preserved(db):
    """User-added custom models survive the refresh; custom openai_compat entries don't."""
    stale = _default_list() + [
        {"provider": "ollama", "model": "my-local:13b", "label": "my-local:13b (custom)", "custom": True},
        {"provider": "openai_compat", "model": "x/y", "label": "x/y (custom)", "custom": True},
    ]
    db.add(Setting(key="llm_models_list", value=json.dumps(stale)))
    db.commit()

    migrate_llm_settings(db)

    result = json.loads(db.query(Setting).filter(Setting.key == "llm_models_list").first().value)
    assert {"provider": "ollama", "model": "my-local:13b", "label": "my-local:13b (custom)",
            "custom": True} in result
    assert not any(m["provider"] == "openai_compat" for m in result)


def test_openai_compat_provider_repointed(db):
    db.add(Setting(key="llm_provider", value="openai_compat"))
    db.add(Setting(key="email_llm_provider", value="claude_code"))
    db.commit()

    migrate_llm_settings(db)

    assert db.query(Setting).filter(Setting.key == "llm_provider").first().value == "openai"
    assert db.query(Setting).filter(Setting.key == "email_llm_provider").first().value == "claude_code"


def test_dated_haiku_model_renamed_to_alias(db):
    db.add(Setting(key="llm_fallback_model", value="claude-haiku-4-5-20251001"))
    db.add(Setting(key="email_llm_model", value="claude-haiku-4-5-20251001"))
    db.add(Setting(key="llm_model", value="claude-sonnet-4-6"))
    db.commit()

    migrate_llm_settings(db)

    # The fallback has no provider, so only the old dated alias is normalized.
    assert db.query(Setting).filter(Setting.key == "llm_fallback_model").first().value == "claude-haiku-4-5"
    # Email inherits the default Claude provider and can be upgraded safely.
    assert db.query(Setting).filter(Setting.key == "email_llm_model").first().value == "claude-haiku-5-5"
    assert db.query(Setting).filter(Setting.key == "llm_model").first().value == "claude-sonnet-5-5"


def test_idempotent(db):
    db.add(Setting(key="llm_models_list", value=json.dumps(_default_list())))
    db.commit()
    migrate_llm_settings(db)
    first = db.query(Setting).filter(Setting.key == "llm_models_list").first().value
    migrate_llm_settings(db)
    second = db.query(Setting).filter(Setting.key == "llm_models_list").first().value
    assert first == second == json.dumps(_default_list())


def test_go_minimax_and_qwen_reach_an_existing_list_without_overwriting_it(db):
    """#25 follow-up: MiniMax and Qwen answer on Go's chat/completions, so they join the starter
    list. An install that already saw the earlier defaults gains them, and keeps its own
    removals and custom entries."""
    new = {"opencode_go|minimax-m3", "opencode_go|qwen3.8-max", "opencode_go|qwen3.8-flash"}
    key = lambda m: f'{m["provider"]}|{m["model"]}'
    assert new <= {key(m) for m in _default_list()}
    earlier = [m for m in _default_list() if key(m) not in new]
    removed = {"provider": "opencode_go", "model": "hy3"}
    custom = {"provider": "opencode_go", "model": "my-own-go-model"}
    saved = [m for m in earlier if m != removed] + [custom]
    db.add(Setting(key="llm_models_list", value=json.dumps(saved)))
    db.add(Setting(key="llm_seeded_models", value=json.dumps(sorted(key(m) for m in earlier))))
    db.commit()

    migrate_llm_settings(db)

    result = json.loads(db.query(Setting).filter(Setting.key == "llm_models_list").first().value)
    assert result[:len(saved)] == saved                       # the saved list is kept as it was
    assert {key(m) for m in result[len(saved):]} == new       # only the three are appended
    assert removed not in result                              # a removed default stays removed


def test_current_claude_and_codex_defaults_match_cli_pickers():
    """The built-in options are the models shown by the installed CLI catalogs."""
    models = _default_list()
    claude = {"claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-fable-5-2"}
    codex = {
        "gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra",
        "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna", "gpt-5.6-luna",
    }
    for provider, expected in (("claude_api", claude), ("claude_code", claude),
                               ("codex_cli", codex), ("openai", codex)):
        assert {m["model"] for m in models if m["provider"] == provider} == expected


def test_claude_56_arrives_without_changing_existing_selections(db):
    existing = [
        {"provider": "claude_code", "model": "claude-sonnet-5-5"},
        {"provider": "claude_code", "model": "claude-opus-5-5"},
        {"provider": "claude_api", "model": "claude-sonnet-5-5"},
        {"provider": "claude_code", "model": "my-custom", "custom": True},
    ]
    db.add_all([
        Setting(key="llm_models_list", value=json.dumps(existing)),
        Setting(key="llm_seeded_models", value=json.dumps([
            f'{m["provider"]}|{m["model"]}' for m in existing if not m.get("custom")
        ])),
        Setting(key="llm_catalog_202612_migrated", value="1"),
        Setting(key="llm_provider", value="claude_code"),
        Setting(key="llm_model", value="claude-sonnet-5-5"),
    ])
    db.commit()

    migrate_llm_settings(db)

    saved = {r.key: r.value for r in db.query(Setting).filter(Setting.account_id.is_(None))}
    models = json.loads(saved["llm_models_list"])
    assert saved["llm_model"] == "claude-sonnet-5-5"
    assert {"provider": "claude_code", "model": "claude-sonnet-5-5"} in models
    assert {"provider": "claude_code", "model": "claude-opus-5-5"} not in models
    assert {"provider": "claude_code", "model": "my-custom", "custom": True} in models
    for provider in ("claude_code", "claude_api"):
        for model in ("claude-sonnet-5-6", "claude-opus-5-6"):
            assert models.count({"provider": provider, "model": model}) == 1
    first = saved["llm_models_list"]
    migrate_llm_settings(db)
    assert db.query(Setting).filter_by(key="llm_models_list", account_id=None).one().value == first


def test_new_install_defaults_to_sonnet_56():
    from backend.analyzer.llm_client import DEFAULT_MODEL

    assert DEFAULT_SETTINGS["llm_model"][0] == DEFAULT_MODEL == "claude-sonnet-5-6"


def test_refresh_migrates_selected_builtins_and_preserves_custom_models(db):
    custom = {"provider": "claude_api", "model": "claude-opus-4-6",
              "label": "custom opus", "custom": True}
    custom_other = {"provider": "ollama", "model": "my-local:13b", "custom": True}
    stale = [
        {"provider": "claude_code", "model": "claude-sonnet-5"},
        {"provider": "claude_code", "model": "claude-opus-4-8"},
        {"provider": "codex_cli", "model": "gpt-5.6-sol"},
        {"provider": "codex_cli", "model": "gpt-5.5"},
        {"provider": "openai", "model": "gpt-4o"},
        custom, custom_other,
    ]
    seen = [f'{m["provider"]}|{m["model"]}' for m in stale if not m.get("custom")]
    values = {
        "llm_models_list": json.dumps(stale),
        "llm_seeded_models": json.dumps(seen),
        "llm_provider": "claude_code", "llm_model": "claude-sonnet-5",
        "llm_fallback_provider": "codex_cli", "llm_fallback_model": "gpt-5.5",
        "scoring_llm_provider": "codex_cli", "scoring_llm_model": "gpt-5.6-sol",
        "scoring_llm_effort": "none",
        "cv_tailor_llm_provider": "claude_api", "cv_tailor_llm_model": "claude-opus-4-6",
        "email_llm_provider": "antigravity_cli", "email_llm_model": "claude-sonnet-4-6",
    }
    db.add_all(Setting(key=k, value=v) for k, v in values.items())
    db.commit()

    migrate_llm_settings(db)

    saved = {row.key: row.value for row in db.query(Setting).filter(Setting.account_id.is_(None))}
    models = json.loads(saved["llm_models_list"])
    assert saved["llm_model"] == "claude-sonnet-5-5"
    assert saved["scoring_llm_model"] == "gpt-6.2-sol"
    assert saved["scoring_llm_effort"] == ""
    assert saved["llm_fallback_model"] == "gpt-5.5"
    assert saved["cv_tailor_llm_model"] == "claude-opus-4-6"
    assert saved["email_llm_model"] == "claude-sonnet-4-6"
    assert custom in models and custom_other in models
    assert {"provider": "codex_cli", "model": "gpt-5.5"} in models
    assert {"provider": "claude_code", "model": "claude-sonnet-5-5"} in models
    assert not any(m["provider"] == "claude_code" and m["model"] in
                   {"claude-sonnet-5", "claude-opus-4-8"} for m in models)
    assert {"provider": "openai", "model": "gpt-4o"} not in models
    first = saved["llm_models_list"]
    migrate_llm_settings(db)
    assert db.query(Setting).filter_by(key="llm_models_list", account_id=None).one().value == first

    db.query(Setting).filter_by(key="llm_fallback_model", account_id=None).one().value = "gpt-6-luna"
    db.commit()
    migrate_llm_settings(db)
    models = json.loads(db.query(Setting).filter_by(key="llm_models_list", account_id=None).one().value)
    assert {"provider": "codex_cli", "model": "gpt-5.5"} not in models


def test_refresh_respects_member_provider_and_custom_catalog(db, monkeypatch):
    import uuid

    monkeypatch.setattr("backend.accounts.settings.section_mode", lambda *args: "own")
    member_id = uuid.uuid4()
    member_custom = {"provider": "codex_cli", "model": "gpt-5.6-terra", "custom": True}
    owner_list = [{"provider": "claude_api", "model": "claude-sonnet-5"}]
    member_list = [member_custom, {"provider": "claude_code", "model": "claude-sonnet-5"}]
    db.add_all([
        Setting(key="llm_models_list", value=json.dumps(owner_list)),
        Setting(key="llm_provider", value="claude_api"),
        Setting(key="llm_model", value="claude-sonnet-5"),
        Setting(key="llm_models_list", value=json.dumps(member_list), account_id=member_id),
        Setting(key="llm_provider", value="codex_cli", account_id=member_id),
        Setting(key="llm_model", value="gpt-5.6-terra", account_id=member_id),
        Setting(key="scoring_llm_provider", value="claude_code", account_id=member_id),
        Setting(key="scoring_llm_model", value="claude-sonnet-5", account_id=member_id),
    ])
    db.commit()

    migrate_llm_settings(db)

    owner = {r.key: r.value for r in db.query(Setting).filter(Setting.account_id.is_(None))}
    member = {r.key: r.value for r in db.query(Setting).filter(Setting.account_id == member_id)}
    assert owner["llm_model"] == "claude-sonnet-5-5"
    assert member["llm_model"] == "gpt-5.6-terra"
    assert member["scoring_llm_model"] == "claude-sonnet-5-5"
    assert member_custom in json.loads(member["llm_models_list"])
    assert {"provider": "claude_code", "model": "claude-sonnet-5"} not in json.loads(member["llm_models_list"])


def test_legacy_openai_provider_is_resolved_before_model_upgrade(db):
    db.add_all([
        Setting(key="llm_models_list", value=json.dumps([
            {"provider": "openai", "model": "gpt-5.6-sol"},
        ])),
        Setting(key="llm_provider", value="openai_compat"),
        Setting(key="llm_model", value="gpt-5.6-sol"),
    ])
    db.commit()

    migrate_llm_settings(db)

    rows = {r.key: r.value for r in db.query(Setting)}
    assert rows["llm_provider"] == "openai"
    assert rows["llm_model"] == "gpt-6.2-sol"
    assert {"provider": "openai", "model": "gpt-6.2-sol"} in json.loads(rows["llm_models_list"])


def test_selection_upgrade_is_not_repeated_on_later_starts(db):
    db.add_all([
        Setting(key="llm_models_list", value=json.dumps([
            {"provider": "claude_code", "model": "claude-sonnet-5"},
        ])),
        Setting(key="llm_provider", value="claude_code"),
        Setting(key="llm_model", value="claude-sonnet-5"),
    ])
    db.commit()
    migrate_llm_settings(db)
    model = db.query(Setting).filter_by(key="llm_model").one()
    model.value = "claude-sonnet-5"
    db.commit()

    migrate_llm_settings(db)

    assert model.value == "claude-sonnet-5"
