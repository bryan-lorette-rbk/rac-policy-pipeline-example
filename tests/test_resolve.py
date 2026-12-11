import pytest

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.models import DesiredPolicy, ScopeMode
from racpolicy.resolve import resolve
from tests.fake_tenant import FakeTenant
from tests.helpers import policy_data

A1 = "00000000-0000-4000-8000-0000000000a1"
A2 = "00000000-0000-4000-8000-0000000000a2"
A3 = "00000000-0000-4000-8000-0000000000a3"


def policy(**overrides):
    return DesiredPolicy.model_validate(policy_data(**overrides))


def tenant(**kwargs):
    return FakeTenant(
        agents={A1: "Finance Assistant", A2: "Support Bot"},
        tools={"t-search": "web_search", "t-mail": "send_email"},
        categories=("pci", "pii"),
        **kwargs,
    )


def test_policies_without_scope_or_categories_make_no_api_calls():
    fake = tenant()
    resolved = resolve(fake, {"a": policy()})
    assert resolved.scopes == {"a": CanonScope()}
    assert fake.calls == []


def test_names_resolve_to_ids_ignoring_case():
    fake = tenant()
    policies = {
        "a": policy(scope={"agents": {"mode": "ONLY", "names": ["finance assistant"]}}),
        "b": policy(
            name="Other",
            scope={
                "agents": {"mode": "ALL_EXCEPT", "names": ["Support Bot", "Finance Assistant"]},
                "tools": {"mode": "ONLY", "names": ["WEB_SEARCH"]},
            },
        ),
    }
    resolved = resolve(fake, policies)
    assert resolved.scopes["a"].agents == CanonTarget(mode=ScopeMode.ONLY, ids=(A1,))
    assert resolved.scopes["b"].agents == CanonTarget(mode=ScopeMode.ALL_EXCEPT, ids=(A1, A2))
    assert resolved.scopes["b"].tools == CanonTarget(mode=ScopeMode.ONLY, ids=("t-search",))
    assert resolved.agent_names == {A1: "Finance Assistant", A2: "Support Bot"}
    assert resolved.tool_names == {"t-search": "web_search"}


def test_each_name_is_looked_up_once_across_policies():
    fake = tenant()
    scope = {"agents": {"mode": "ONLY", "names": ["Finance Assistant"]}}
    resolve(fake, {"a": policy(scope=scope), "b": policy(name="B", scope=scope)})
    assert fake.calls == ["find_agents_by_name"]


def test_an_unknown_name_fails_and_names_the_policies_that_use_it():
    scope = {"agents": {"mode": "ONLY", "names": ["Ghost"]}}
    with pytest.raises(ConfigError) as error:
        resolve(tenant(), {"a": policy(scope=scope), "b": policy(name="B", scope=scope)})
    assert "agent 'Ghost'" in str(error.value)
    assert "a, b" in str(error.value)
    assert "no discovered agent" in str(error.value)


def test_a_name_matching_two_agents_fails_and_lists_both_ids():
    fake = tenant()
    fake.agents[A3] = "finance assistant"
    scope = {"agents": {"mode": "ONLY", "names": ["Finance Assistant"]}}
    with pytest.raises(ConfigError) as error:
        resolve(fake, {"a": policy(scope=scope)})
    assert "matches 2 agents" in str(error.value)
    assert A1 in str(error.value) and A3 in str(error.value)


def test_every_problem_is_reported_at_once():
    policies = {
        "a": policy(
            categories=["nope"],
            scope={
                "agents": {"mode": "ONLY", "names": ["Ghost"]},
                "tools": {"mode": "ONLY", "names": ["ghost_tool"]},
            },
        )
    }
    with pytest.raises(ConfigError) as error:
        resolve(tenant(), policies)
    assert len(error.value.problems) == 3
    text = str(error.value)
    assert "agent 'Ghost'" in text and "tool 'ghost_tool'" in text and "category 'nope'" in text
    assert "valid categories: pci, pii" in text


def test_known_categories_pass():
    fake = tenant()
    resolve(fake, {"a": policy(categories=["pii", "pci"])})
    assert fake.calls == ["list_categories"]
