import pytest
from typer.testing import CliRunner

from racpolicy import cli
from racpolicy.loader import snapshot_path
from racpolicy.snapshot import load_snapshot, save_snapshot
from tests.fake_tenant import FakeTenant
from tests.helpers import write_env

runner = CliRunner()
TENANT = "example.my.rubrik.com"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    write_env(tmp_path)
    monkeypatch.setenv("RAC_DEV_CLIENT_ID", "client|abc")
    monkeypatch.setenv("RAC_DEV_CLIENT_SECRET", "fake-secret-value-123456")
    return tmp_path


@pytest.fixture
def fake(monkeypatch):
    tenant = FakeTenant()
    monkeypatch.setattr(cli, "open_client", lambda config: tenant)
    return tenant


def run(repo, *args):
    return runner.invoke(cli.app, [*args, "--env", "dev", "--root", str(repo)])


def test_capture_writes_every_policy_and_marks_them_unmanaged(repo, fake):
    fake.add_policy(name="Custom one")
    fake.add_policy(name="Built-in one", source="BUILT_IN", naturalLanguageRule=None)
    result = run(repo, "capture")
    assert result.exit_code == 0, result.output
    saved = load_snapshot(snapshot_path(repo, "dev"), TENANT)
    assert sorted(r.policy.name for r in saved.policies) == ["Built-in one", "Custom one"]
    assert all(r.key is None for r in saved.policies)
    assert "2 policies" in result.output


def test_capture_twice_keeps_keys_and_baselines(repo, fake):
    node = fake.add_policy(name="Managed")
    assert run(repo, "capture").exit_code == 0
    path = snapshot_path(repo, "dev")
    saved = load_snapshot(path, TENANT)
    record = saved.policies[0].model_copy(
        update={"key": "managed", "baseline": saved.policies[0].policy}
    )
    save_snapshot(path, saved.with_policies([record]))
    fake.policies[node["id"]]["status"] = "ACTIVE"
    assert run(repo, "capture").exit_code == 0
    after = load_snapshot(path, TENANT).policies[0]
    assert after.key == "managed"
    assert after.policy.status.value == "ACTIVE"
    assert after.baseline.status.value == "INACTIVE"


def test_invalid_env_exits_2_without_reading_anything(repo, fake):
    result = runner.invoke(cli.app, ["capture", "--env", "../x", "--root", str(repo)])
    assert result.exit_code == 2
    assert "invalid --env" in result.output
    assert fake.calls == []


def test_a_missing_environment_file_exits_2(repo, fake):
    result = runner.invoke(cli.app, ["capture", "--env", "prod", "--root", str(repo)])
    assert result.exit_code == 2
    assert "does not exist" in result.output


def test_missing_credentials_exit_2_and_name_the_variables(tmp_path, monkeypatch):
    write_env(tmp_path)
    monkeypatch.delenv("RAC_DEV_CLIENT_ID", raising=False)
    monkeypatch.delenv("RAC_DEV_CLIENT_SECRET", raising=False)
    result = runner.invoke(cli.app, ["capture", "--env", "dev", "--root", str(tmp_path)])
    assert result.exit_code == 2
    assert "RAC_DEV_CLIENT_ID" in result.output and "RAC_DEV_CLIENT_SECRET" in result.output


def test_a_snapshot_for_another_tenant_exits_2(repo, fake):
    fake.add_policy()
    assert run(repo, "capture").exit_code == 0
    write_env(repo, tenant="other.my.rubrik.com")
    result = run(repo, "capture")
    assert result.exit_code == 2
    assert "tenant" in result.output


def test_an_unexpected_crash_is_scrubbed_and_exits_2(repo, monkeypatch):
    """The real open_client registers the secret from the environment. Only the
    client class is replaced, by one that crashes with the secret in its message."""
    secret = "fake-secret-value-123456"

    class Boom(FakeTenant):
        def __init__(self, tenant, client_id, client_secret):
            super().__init__()

        def list_policies(self, **kwargs):
            raise RuntimeError(f"boom with {secret}")

    monkeypatch.setattr(cli, "GraphClient", Boom)
    result = run(repo, "capture")
    assert result.exit_code == 2
    assert secret not in result.output
    assert "boom" in result.output


def test_bare_invocation_prints_usage():
    result = runner.invoke(cli.app, [])
    assert "capture" in result.output
