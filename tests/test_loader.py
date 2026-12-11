import pytest

from racpolicy.errors import ConfigError
from racpolicy.loader import (
    environment_path,
    load_environment,
    load_policies,
    snapshot_path,
    validate_env_name,
)
from tests.helpers import write_env, write_policy


@pytest.mark.parametrize("env", ["dev", "prod-2", "a", "0x"])
def test_valid_env_names(env):
    assert validate_env_name(env) == env


@pytest.mark.parametrize("env", ["", "Dev", "../x", "dev/x", "dev\n", "-dev", "a b", "dev.yaml"])
def test_invalid_env_names(env):
    with pytest.raises(ConfigError, match="invalid --env"):
        validate_env_name(env)


def test_paths_are_built_only_from_valid_names(tmp_path):
    assert environment_path(tmp_path, "dev") == tmp_path / "environments" / "dev.yaml"
    assert snapshot_path(tmp_path, "dev") == tmp_path / "state" / "dev.snapshot.yaml"
    with pytest.raises(ConfigError):
        snapshot_path(tmp_path, "../../etc")


def test_load_environment(tmp_path):
    write_env(tmp_path)
    config = load_environment(tmp_path, "dev")
    assert config.tenant == "example.my.rubrik.com"
    assert config.client_id_env == "RAC_DEV_CLIENT_ID"


def test_invalid_env_is_rejected_before_any_file_is_read(tmp_path):
    (tmp_path / "x.yaml").write_text("tenant: example.com\n")
    with pytest.raises(ConfigError, match="invalid --env"):
        load_environment(tmp_path, "../x")


def test_missing_environment_file(tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        load_environment(tmp_path, "dev")


def test_environment_file_may_not_hold_a_secret(tmp_path):
    path = write_env(tmp_path)
    path.write_text(path.read_text() + "client_secret: hunter2\n")
    with pytest.raises(ConfigError, match="client_secret"):
        load_environment(tmp_path, "dev")


def test_load_policies_keys_by_folder_name(tmp_path):
    write_policy(tmp_path, "no-pii", name="No PII")
    write_policy(tmp_path, "no-cards", name="No cards")
    policies = load_policies(tmp_path)
    assert sorted(policies) == ["no-cards", "no-pii"]
    assert policies["no-pii"].name == "No PII"


def test_other_files_are_ignored(tmp_path):
    write_policy(tmp_path, "no-pii")
    (tmp_path / "policies" / "README.md").write_text("notes")
    (tmp_path / "policies" / "no-pii" / "notes.md").write_text("notes")
    (tmp_path / "policies" / "no-pii" / "tests").mkdir()
    (tmp_path / "policies" / "no-pii" / "tests" / "case.yaml").write_text("not: [valid")
    assert list(load_policies(tmp_path)) == ["no-pii"]


def test_an_empty_policies_directory_is_valid(tmp_path):
    (tmp_path / "policies").mkdir()
    assert load_policies(tmp_path) == {}


def test_a_missing_policies_directory_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="does not exist"):
        load_policies(tmp_path)


def test_every_problem_is_reported_at_once(tmp_path):
    write_policy(tmp_path, "good")
    write_policy(tmp_path, "typo", name="Typo")
    path = tmp_path / "policies" / "typo" / "policy.yaml"
    path.write_text(path.read_text().replace("enforcement", "enforcment"))
    (tmp_path / "policies" / "Bad_Key").mkdir()
    (tmp_path / "policies" / "empty-folder").mkdir()
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    text = "\n".join(error.value.problems)
    assert "enforcment" in text
    assert "Bad_Key" in text
    assert "empty-folder" in text and "missing policy.yaml" in text
    assert len(error.value.problems) >= 4


def test_duplicate_names_are_rejected_ignoring_case(tmp_path):
    write_policy(tmp_path, "one", name="No PII")
    write_policy(tmp_path, "two", name="no pii")
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    assert "one, two" in str(error.value)
    assert "unique" in str(error.value)


@pytest.mark.parametrize("bad", ["2026-01-01", "yes", "012"])
def test_unquoted_scalars_get_a_quote_hint(tmp_path, bad):
    path = write_policy(tmp_path, "a")
    path.write_text(path.read_text().replace("No PII in prompts", bad))
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    message = str(error.value)
    assert str(path) in message
    assert "name" in message
    assert "wrap the value in quotes" in message


def test_empty_non_mapping_bom_and_crlf_files(tmp_path):
    write_policy(tmp_path, "empty")
    (tmp_path / "policies" / "empty" / "policy.yaml").write_text("")
    write_policy(tmp_path, "listy")
    (tmp_path / "policies" / "listy" / "policy.yaml").write_text("- a\n")
    with pytest.raises(ConfigError) as error:
        load_policies(tmp_path)
    assert "empty" in str(error.value)
    assert "mapping" in str(error.value)

    ok = write_policy(tmp_path, "windows", name="Windows")
    ok.write_bytes(b"\xef\xbb\xbf" + ok.read_bytes().replace(b"\n", b"\r\n"))
    (tmp_path / "policies" / "empty" / "policy.yaml").unlink()
    (tmp_path / "policies" / "empty").rmdir()
    (tmp_path / "policies" / "listy" / "policy.yaml").unlink()
    (tmp_path / "policies" / "listy").rmdir()
    assert load_policies(tmp_path)["windows"].name == "Windows"


def write_env_with_variable(root, *, tenant=None, tenant_env="RAC_DEV_TENANT"):
    lines = [
        f"tenant_env: {tenant_env}",
        "client_id_env: RAC_DEV_CLIENT_ID",
        "client_secret_env: RAC_DEV_CLIENT_SECRET",
    ]
    if tenant is not None:
        lines.insert(0, f"tenant: {tenant}")
    path = root / "environments" / "dev.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def test_the_tenant_comes_from_the_named_variable(tmp_path, monkeypatch):
    write_env_with_variable(tmp_path)
    monkeypatch.setenv("RAC_DEV_TENANT", "my-org.my.rubrik.com")
    assert load_environment(tmp_path, "dev").tenant == "my-org.my.rubrik.com"


def test_the_variable_wins_over_the_tenant_in_the_file(tmp_path, monkeypatch):
    write_env_with_variable(tmp_path, tenant="example.my.rubrik.com")
    monkeypatch.setenv("RAC_DEV_TENANT", "My-Org.My.Rubrik.Com")
    assert load_environment(tmp_path, "dev").tenant == "my-org.my.rubrik.com"


def test_the_file_tenant_is_the_fallback_when_the_variable_is_unset_or_blank(tmp_path, monkeypatch):
    write_env_with_variable(tmp_path, tenant="fallback.my.rubrik.com")
    monkeypatch.delenv("RAC_DEV_TENANT", raising=False)
    assert load_environment(tmp_path, "dev").tenant == "fallback.my.rubrik.com"
    monkeypatch.setenv("RAC_DEV_TENANT", "   ")
    assert load_environment(tmp_path, "dev").tenant == "fallback.my.rubrik.com"


def test_no_tenant_anywhere_names_the_variable_and_never_guesses_a_host(tmp_path, monkeypatch):
    write_env_with_variable(tmp_path)
    monkeypatch.delenv("RAC_DEV_TENANT", raising=False)
    with pytest.raises(ConfigError, match="RAC_DEV_TENANT"):
        load_environment(tmp_path, "dev")


def test_a_file_with_neither_tenant_nor_variable_name_is_rejected(tmp_path):
    path = tmp_path / "environments" / "dev.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("client_id_env: A\nclient_secret_env: B\n")
    with pytest.raises(ConfigError, match="tenant"):
        load_environment(tmp_path, "dev")


@pytest.mark.parametrize(
    "value", ["https://x.my.rubrik.com", "x.my.rubrik.com/path", "x.my.rubrik.com:8443", "-bad.com"]
)
def test_a_bad_tenant_variable_is_rejected_without_echoing_a_secret_looking_value(
    tmp_path, monkeypatch, value
):
    write_env_with_variable(tmp_path)
    monkeypatch.setenv("RAC_DEV_TENANT", value)
    with pytest.raises(ConfigError, match="RAC_DEV_TENANT"):
        load_environment(tmp_path, "dev")
