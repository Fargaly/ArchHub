"""Coherence audit 001, brief B2: one owner per value (model route, workspace policy, plan words, Settings row text).

Each test writes the old duplicate shape to disk, reads through the owner, and checks the value moved to the one
owner file with nothing lost and the duplicate key gone.
"""
import json

import pytest


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = tmp_path / "state"
    (root / "settings").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(root))
    return root


def _owner(state, me=None):
    from nodelang.settings_owner import AccountFiles, SettingsOwner
    me = me or {"email": "qa@example.test", "user_id": "u-qa", "plan": "solo"}

    def cloud(method, path, body=None, **_):
        if path == "/v1/me":
            return dict(me)
        if path == "/v1/billing/plans":
            return {"tiers": [{"tier": "solo"}, {"tier": "studio"}, {"tier": "firm"}]}
        return {}
    return SettingsOwner(AccountFiles(state / "settings" / "account.json"), cloud=cloud, dependencies=object())


def test_provider_preference_moves_to_the_agent_route_and_leaves_the_file(state):
    from nodelang.settings_owner import read_router_settings
    path = state / "settings" / "router.json"
    path.write_text(json.dumps({"default_model": "openrouter/free", "free_first": True,
                                "agents": {"codex": {"prompt": "Be brief"}},
                                "providerPreferences": {"codex": "openrouter/free", "openrouter": "openrouter/free"}}),
                    encoding="utf-8")
    values = read_router_settings()
    assert "providerPreferences" not in values
    assert values["agents"]["codex"] == {"prompt": "Be brief", "model": "openrouter/free"}  # nothing lost
    assert values["agents"]["openrouter"] == {"model": "openrouter/free"}
    assert "providerPreferences" not in json.loads(path.read_text(encoding="utf-8")), "the duplicate key is deleted"


def test_a_model_already_on_the_agent_wins_over_the_old_preference(state):
    from nodelang.settings_owner import read_router_settings
    (state / "settings" / "router.json").write_text(json.dumps({
        "default_model": "openrouter/free", "free_first": True,
        "agents": {"codex": {"model": "openrouter/free"}},
        "providerPreferences": {"codex": "openrouter/other:free"}}), encoding="utf-8")
    assert read_router_settings()["agents"]["codex"]["model"] == "openrouter/free"


def test_provider_model_writes_only_the_agent_route_and_reset_removes_it(state):
    from nodelang.settings_owner import SettingsOwner, read_router_settings
    owner = SettingsOwner(None, dependencies=object())
    before = read_router_settings()["default_model"]
    owner.setProviderModel("openrouter", "openrouter/other:free")
    after = read_router_settings()
    assert after["agents"]["openrouter"]["model"] == "openrouter/other:free"
    assert after["default_model"] == before, "one provider's model never changes the global default"
    owner.setProviderModel("openrouter", None)
    assert "openrouter" not in read_router_settings()["agents"]


def test_workspace_policy_lives_on_its_workspace_row_and_old_account_values_migrate(state):
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "workspace:a", "path": str(state), "privacy": "private"}]}), encoding="utf-8")
    account = state / "settings" / "account.json"
    account.write_text(json.dumps({"account:u-qa": {"workspacePolicies": {
        "workspace:a": {"rules": "Keep drawings private"}, "workspace:gone": {"privacy": "Secret"}}}}), encoding="utf-8")
    owner = _owner(state)
    result = owner.setWorkspaceRules("workspace:a", {"privacy": "Internal"})
    assert result["policy"] == {"rules": "Keep drawings private", "privacy": "Internal"}
    row = json.loads((state / "settings" / "workspaces.json").read_text(encoding="utf-8"))["roots"][0]
    assert row["policy"] == {"rules": "Keep drawings private", "privacy": "Internal"}
    assert row["privacy"] == "private", "the registration class is a different value and stays"
    left = json.loads(account.read_text(encoding="utf-8"))["account:u-qa"]["workspacePolicies"]
    assert left == {"workspace:gone": {"privacy": "Secret"}}, "only the unregistered folder's policy waits in the old key"


def test_the_account_file_no_longer_answers_for_the_active_workspace_or_scope(state):
    from nodelang.settings_owner import SettingsOwner
    assert not hasattr(SettingsOwner, "readOperations")
    assert not hasattr(SettingsOwner, "setSettingsScope")
    assert "setWorkspaceRules" in SettingsOwner.ACCOUNT


def test_one_plan_vocabulary_from_the_account_owner(state):
    account = state / "settings" / "account.json"
    account.write_text(json.dumps({"account:u-qa": {"billing": {"requestedPlan": "Office"}}}), encoding="utf-8")
    owner = _owner(state, {"email": "qa@example.test", "user_id": "u-qa", "plan": "solo"})
    billing = owner.refreshBilling()
    assert billing["profile"]["plan"] == "Solo"
    assert billing["billing"]["requestedPlan"] == "Studio", "a saved old word reads as the same plan"
    assert billing["billing"]["planOptions"] == ["Solo", "Studio", "Firm"]
    owner.setBilling({"requestedPlan": "Firm"})
    with pytest.raises(ValueError):
        owner.setBilling({"requestedPlan": "Team"})


def test_settings_rows_carry_their_text_from_the_owner(state):
    from nodelang.settings_owner import preference_settings
    rows = {row["id"]: row for row in preference_settings()["appearanceSettings"]}
    assert rows["Projects.Stage"]["help"] == "Agents pick checks and deliverables for this stage"
    assert rows["Projects.Area"]["presentation"] == "seg"
    assert rows["Projects.Length precision"]["presentation"] == "step"
    assert rows["Appearance.Accent colour"]["presentation"] == "color"
