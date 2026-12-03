import shutil

import pytest
from typer.testing import CliRunner

from racpolicy import cli
from racpolicy.loader import snapshot_path
from racpolicy.snapshot import load_snapshot
from tests.fake_tenant import FakeTenant
from tests.helpers import write_env, write_policy

runner = CliRunner()
TENANT = "example.my.rubrik.com"
A1 = "00000000-0000-4000-8000-0000000000a1"
SCOPE = {
    "agents": {"mode": "ONLY", "names": ["finance assistant"]},
    "tools": {"mode": "ALL_EXCEPT", "names": ["WEB_SEARCH"]},
}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    write_env(tmp_path)
    monkeypatch.setenv("RAC_DEV_CLIENT_ID", "client|abc")
    monkeypatch.setenv("RAC_DEV_CLIENT_SECRET", "fake-secret-value-123456")
    return tmp_path


@pytest.fixture
def fake(monkeypatch):
    tenant = FakeTenant(
        agents={A1: "Finance Assistant"}, tools={"t1": "web_search"}, categories=("pci",)
    )
    monkeypatch.setattr(cli, "open_client", lambda config: tenant)
    return tenant


def run(repo, *args, input=None):
    return runner.invoke(
        cli.app, [*args, "--env", "dev", "--root", str(repo)], input=input
    )


def snapshot(repo):
    return load_snapshot(snapshot_path(repo, "dev"), TENANT)


def test_help_lists_every_command():
    result = runner.invoke(cli.app, ["--help"])
    for command in ("capture", "plan", "check", "apply"):
        assert command in result.output


def test_plan_shows_the_plan_and_changes_nothing(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "plan")
    assert result.exit_code == 0
    assert "CREATE no-pii" in result.output
    assert "Flag prompts that contain personal data." in result.output
    assert fake.policies == {}
    assert not snapshot_path(repo, "dev").exists()


def test_apply_creates_then_a_second_run_and_check_agree(repo, fake):
    write_policy(repo, "no-pii")
    first = run(repo, "apply", "--yes")
    assert first.exit_code == 0, first.output
    assert "1 created" in first.output
    assert len(fake.policies) == 1
    assert snapshot(repo).managed()["no-pii"].baseline is not None

    again = run(repo, "apply", "--yes")
    assert again.exit_code == 0 and "Nothing was applied" in again.output
    checked = run(repo, "check")
    assert checked.exit_code == 0 and "check passed" in checked.output
    assert "No changes" in run(repo, "plan").output


def test_check_fails_when_the_repo_and_tenant_disagree(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "check")
    assert result.exit_code == 1
    assert "check failed" in result.output


def test_declining_the_prompt_changes_nothing(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "apply", input="n\n")
    assert result.exit_code == 1
    assert "Aborted" in result.output
    assert fake.policies == {}


def test_accepting_the_prompt_applies(repo, fake):
    write_policy(repo, "no-pii")
    result = run(repo, "apply", input="y\n")
    assert result.exit_code == 0
    assert len(fake.policies) == 1


def test_nothing_pending_means_no_prompt(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    result = run(repo, "apply")
    assert result.exit_code == 0
    assert "Confirm" not in result.output and "Apply these changes" not in result.output


def test_tenant_drift_is_skipped_until_overwrite_drift(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    (policy_id,) = fake.policies
    fake.policies[policy_id]["enforcementType"] = "BLOCK"

    checked = run(repo, "check")
    assert checked.exit_code == 1 and "tenant drift" in checked.output

    skipped = run(repo, "apply", "--yes")
    assert skipped.exit_code == 1
    assert "SKIPPED no-pii" in skipped.output and "--overwrite-drift" in skipped.output
    assert fake.policies[policy_id]["enforcementType"] == "BLOCK"

    forced = run(repo, "apply", "--yes", "--overwrite-drift")
    assert forced.exit_code == 0
    assert fake.policies[policy_id]["enforcementType"] == "MONITOR"
    assert run(repo, "check").exit_code == 0


def test_a_removed_file_needs_allow_delete(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    shutil.rmtree(repo / "policies" / "no-pii")

    skipped = run(repo, "apply", "--yes")
    assert skipped.exit_code == 1
    assert "--allow-delete" in skipped.output
    assert len(fake.policies) == 1

    done = run(repo, "apply", "--yes", "--allow-delete")
    assert done.exit_code == 0 and "1 deleted" in done.output
    assert fake.policies == {}
    assert snapshot(repo).managed() == {}


def test_unmanaged_policies_survive_every_flag(repo, fake):
    stranger = fake.add_policy(name="Created in the UI")
    write_policy(repo, "no-pii")
    result = run(repo, "apply", "--yes", "--allow-delete", "--overwrite-drift")
    assert result.exit_code == 0
    assert stranger["id"] in fake.policies
    assert snapshot(repo).by_id()[stranger["id"]].key is None


def test_scope_names_resolve_to_ids(repo, fake):
    write_policy(repo, "finance", name="Finance", scope=SCOPE)
    assert run(repo, "apply", "--yes").exit_code == 0
    (node,) = fake.policies.values()
    assert node["scope"]["agents"] == {"mode": "ONLY", "ids": [A1]}
    assert node["scope"]["tools"] == {"mode": "ALL_EXCEPT", "ids": ["t1"]}
    record = snapshot(repo).managed()["finance"]
    assert record.scope_names.agents == {A1: "Finance Assistant"}
    assert run(repo, "check").exit_code == 0


def test_an_unknown_agent_exits_2_and_writes_nothing(repo, fake):
    write_policy(repo, "ghost", scope={"agents": {"mode": "ONLY", "names": ["Ghost"]}})
    result = run(repo, "apply", "--yes")
    assert result.exit_code == 2
    assert "agent 'Ghost'" in result.output
    assert fake.policies == {} and not snapshot_path(repo, "dev").exists()


def test_an_invalid_policy_exits_2_before_any_api_call(repo, fake):
    path = write_policy(repo, "typo")
    path.write_text(path.read_text().replace("enforcement", "enforcment"))
    result = run(repo, "plan")
    assert result.exit_code == 2
    assert "enforcment" in result.output
    assert fake.calls == []


def test_ambiguous_adoption_exits_2(repo, fake):
    fake.add_policy()
    fake.add_policy()
    write_policy(repo, "no-pii")
    result = run(repo, "apply", "--yes")
    assert result.exit_code == 2
    assert "ambiguous" in result.output
    assert len(fake.policies) == 2


def test_an_existing_policy_is_adopted_by_name(repo, fake):
    fake.add_policy()
    write_policy(repo, "no-pii")
    result = run(repo, "apply", "--yes")
    assert result.exit_code == 0 and "1 adopted" in result.output
    assert len(fake.policies) == 1


def test_a_snapshot_for_another_tenant_exits_2_before_any_api_call(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    write_env(repo, tenant="other.my.rubrik.com")
    fake.calls.clear()
    result = run(repo, "plan")
    assert result.exit_code == 2
    assert "tenant" in result.output
    assert fake.calls == []


def test_a_hand_edited_snapshot_is_a_readable_error(repo, fake):
    write_policy(repo, "no-pii")
    run(repo, "apply", "--yes")
    path = snapshot_path(repo, "dev")
    path.write_text(path.read_text().replace("key: no-pii", "key: No_Pii"))
    result = run(repo, "plan")
    assert result.exit_code == 2
    assert "Traceback" not in result.output
    assert "key" in result.output
