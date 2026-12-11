import pytest
from pydantic import ValidationError

from racpolicy.models import (
    DesiredPolicy,
    Enforcement,
    EnvironmentConfig,
    ScopeMode,
    Status,
)
from tests.helpers import policy_data

SAFE_EXAMPLE = {"classification": "SAFE", "content": "a"}
ENV_DATA = {
    "tenant": "example.my.rubrik.com",
    "client_id_env": "A_ID",
    "client_secret_env": "A_SECRET",
}


def rule_with(**fields):
    return {"rule": {"instructions": "ok", **fields}}


def test_minimal_policy_gets_defaults():
    policy = DesiredPolicy.model_validate(policy_data())
    assert policy.kind == "custom"
    assert policy.status is Status.INACTIVE
    assert policy.enforcement is Enforcement.MONITOR
    assert policy.scope.agents is None and policy.scope.tools is None
    assert policy.categories == ()
    assert policy.metadata.owner is None


def test_a_full_policy_parses():
    policy = DesiredPolicy.model_validate(
        policy_data(
            description="Flags card numbers.",
            categories=["pci"],
            rule={
                "instructions": "Flag card numbers.",
                "definitions": "A card number is 13 to 19 digits.",
                "safe": "Last four digits only.",
                "violates": "A full number.",
                "examples": [{"classification": "VIOLATES", "content": "4111 1111 1111 1111"}],
            },
            scope={"agents": {"mode": "ONLY", "names": ["Finance Assistant"]}},
            metadata={"owner": "finance-security", "tags": ["pci"]},
        )
    )
    assert policy.scope.agents.mode is ScopeMode.ONLY
    assert policy.scope.agents.names == ("Finance Assistant",)
    assert policy.rule.examples[0].content == "4111 1111 1111 1111"


def test_a_typo_in_a_field_name_is_an_error():
    data = policy_data()
    data["enforcment"] = data.pop("enforcement")
    with pytest.raises(ValidationError) as error:
        DesiredPolicy.model_validate(data)
    assert "enforcment" in str(error.value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "x" * 256},
        {"description": "x" * 2001},
        {"kind": "built-in"},
        {"status": "yes"},
        {"monitored_surfaces": []},
        {"enforced_surfaces": ["PROMPT", "PROMPT"]},
        {"categories": ["pci", "pci"]},
        {"rule": {"instructions": ""}},
        {"rule": {"instructions": "   \n"}},
        {"rule": {"instructions": "x" * 16001}},
        rule_with(safe="x" * 16001),
        rule_with(examples=[SAFE_EXAMPLE] * 21),
        rule_with(examples=[{"classification": "MAYBE", "content": "a"}]),
        rule_with(examples=[{"classification": "SAFE", "content": "x" * 2001}]),
        {"scope": {"agents": {"mode": "ONLY", "names": []}}},
        {"scope": {"agents": {"mode": "ONLY", "names": ["a"] * 2}}},
        {"scope": {"agents": {"mode": "ONLY", "names": ["PII", "pii"]}}},
        {"scope": {"agents": {"mode": "ONLY", "names": ["  "]}}},
        {"scope": {"agents": {"mode": "SOME", "names": ["a"]}}},
        {"scope": {"tools": {"mode": "ONLY", "names": [f"t{i}" for i in range(501)]}}},
        {"scope": {"agents": {"mode": "ONLY", "ids": ["x"]}}},
    ],
)
def test_invalid_policies_are_rejected(overrides):
    with pytest.raises(ValidationError):
        DesiredPolicy.model_validate(policy_data(**overrides))


def test_scope_names_are_stripped():
    policy = DesiredPolicy.model_validate(
        policy_data(scope={"tools": {"mode": "ALL_EXCEPT", "names": ["  Search  "]}})
    )
    assert policy.scope.tools.names == ("Search",)


def test_models_are_immutable():
    policy = DesiredPolicy.model_validate(policy_data())
    with pytest.raises(ValidationError):
        policy.name = "other"


def test_environment_config_lowercases_the_tenant():
    config = EnvironmentConfig.model_validate({**ENV_DATA, "tenant": "Example.My.Rubrik.com"})
    assert config.tenant == "example.my.rubrik.com"


@pytest.mark.parametrize(
    "overrides",
    [
        {"tenant": "https://example.my.rubrik.com"},
        {"tenant": "example.my.rubrik.com/path"},
        {"tenant": "example.my.rubrik.com:8443"},
        {"tenant": "-bad.example.com"},
        {"tenant": ""},
        {"client_id_env": "has space"},
        {"client_secret_env": "1STARTS_WITH_DIGIT"},
        {"client_secret": "inline-secret"},
    ],
)
def test_invalid_environment_configs_are_rejected(overrides):
    with pytest.raises(ValidationError):
        EnvironmentConfig.model_validate({**ENV_DATA, **overrides})


def test_tenant_env_must_be_a_variable_name():
    data = {k: v for k, v in ENV_DATA.items() if k != "tenant"}
    assert EnvironmentConfig.model_validate({**data, "tenant_env": "RAC_DEV_TENANT"}).tenant_env
    for bad in ("has space", "1STARTS_WITH_DIGIT", "", "https://x.com"):
        with pytest.raises(ValidationError):
            EnvironmentConfig.model_validate({**data, "tenant_env": bad})
