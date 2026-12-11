import pytest

from racpolicy.canon import CanonRule, CanonScope, CanonTarget
from racpolicy.errors import ApiError
from racpolicy.models import DesiredPolicy, Enforcement, ScopeMode, Source, Status, Surface
from racpolicy.normalize import (
    canon_from_api,
    canon_from_desired,
    create_input,
    live_from_api,
    update_input,
)
from racpolicy.output import register_secret
from tests.helpers import api_node, policy_data

AGENT = "00000000-0000-4000-8000-0000000000a1"
AGENT_2 = "00000000-0000-4000-8000-0000000000a2"


def desired(**overrides):
    return DesiredPolicy.model_validate(policy_data(**overrides))


def want(**overrides):
    return canon_from_desired(desired(**overrides), CanonScope())


def test_a_file_and_the_api_agree_on_the_default_policy():
    assert canon_from_desired(desired(), CanonScope()) == canon_from_api(api_node())


def test_null_and_empty_values_normalize_the_same_way():
    node = api_node(
        description="",
        scope={"agents": None, "tools": {"mode": "ALL_EXCEPT", "ids": []}},
        monitoredSurfaces=["TOOL_CALL", "PROMPT"],
        categories=[{"name": "pii"}, {"name": "pci"}],
    )
    node["naturalLanguageRule"].update(definitions="", safe="", violates="")
    policy = canon_from_api(node)
    assert policy.description is None
    assert policy.scope == CanonScope()
    assert policy.monitored_surfaces == (Surface.PROMPT, Surface.TOOL_CALL)
    assert policy.categories == ("pci", "pii")
    assert policy.rule.definitions is None and policy.rule.safe is None


def test_scope_ids_are_sorted_and_unique():
    agents = {"mode": "ONLY", "ids": [AGENT_2, AGENT, AGENT]}
    node = api_node(scope={"agents": agents, "tools": None})
    assert canon_from_api(node).scope.agents == CanonTarget(
        mode=ScopeMode.ONLY, ids=(AGENT, AGENT_2)
    )


def test_a_built_in_policy_has_no_rule():
    live = live_from_api(api_node(source="BUILT_IN", naturalLanguageRule=None))
    assert live.source is Source.BUILT_IN
    assert live.policy.rule is None
    assert live.id == "00000000-0000-4000-8000-000000000001"
    assert live.is_added_to_account is True


def test_examples_keep_their_order():
    node = api_node()
    node["naturalLanguageRule"]["examples"] = [
        {"classification": "VIOLATES", "content": "b"},
        {"classification": "SAFE", "content": "a"},
    ]
    contents = [e.content for e in canon_from_api(node).rule.examples]
    assert contents == ["b", "a"]


@pytest.mark.parametrize(
    "node",
    [
        api_node(status="PAUSED"),
        {key: value for key, value in api_node().items() if key != "severity"},
        api_node(scope="everything"),
    ],
)
def test_an_unexpected_shape_is_an_api_error(node):
    with pytest.raises(ApiError, match="unexpected shape"):
        canon_from_api(node)


def test_create_input_for_a_full_policy():
    scope = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(AGENT,)))
    policy = canon_from_desired(
        desired(
            description="Flags card numbers.",
            status="ACTIVE",
            categories=["pci"],
            rule={
                "instructions": "Flag card numbers.",
                "safe": "Last four only.",
                "examples": [{"classification": "VIOLATES", "content": "4111"}],
            },
        ),
        scope,
    )
    assert create_input(policy) == {
        "name": "No PII in prompts",
        "description": "Flags card numbers.",
        "status": "ACTIVE",
        "enforcementType": "MONITOR",
        "severity": "HIGH",
        "monitoredSurfaces": ["PROMPT"],
        "enforcedSurfaces": ["PROMPT"],
        "categories": ["pci"],
        "naturalLanguageRule": {
            "instructions": "Flag card numbers.",
            "safe": "Last four only.",
            "examples": [{"classification": "VIOLATES", "content": "4111"}],
        },
        "scope": {"agents": {"mode": "ONLY", "ids": [AGENT]}},
    }


def test_create_input_omits_empty_optional_fields():
    item = create_input(want())
    assert set(item) == {
        "name",
        "status",
        "enforcementType",
        "severity",
        "monitoredSurfaces",
        "enforcedSurfaces",
        "naturalLanguageRule",
    }


def test_create_input_needs_a_rule():
    built_in = canon_from_api(api_node(source="BUILT_IN", naturalLanguageRule=None))
    with pytest.raises(ValueError, match="needs a rule"):
        create_input(built_in)


def test_update_input_is_none_when_nothing_changed():
    assert update_input("p1", want(), want()) is None


def test_update_input_sends_only_changed_fields():
    live = want()
    new = want(status="ACTIVE", enforcement="BLOCK")
    assert update_input("p1", live, new) == {
        "policyId": "p1",
        "status": "ACTIVE",
        "enforcementType": Enforcement.BLOCK.value,
    }


def test_update_input_wraps_surfaces_and_categories():
    live = want()
    new = want(monitored_surfaces=["PROMPT", "TOOL_CALL"], categories=["pci"])
    item = update_input("p1", live, new)
    assert item["monitoredSurfaces"] == {"values": ["PROMPT", "TOOL_CALL"]}
    assert item["categories"] == {"values": ["pci"]}
    assert "enforcedSurfaces" not in item


def test_update_input_clears_with_explicit_empty_values():
    live = canon_from_desired(desired(description="old", categories=["pci"]), CanonScope())
    item = update_input("p1", live, want())
    assert item["description"] == ""
    assert item["categories"] == {"values": []}


def test_update_input_sends_the_full_rule():
    live = canon_from_desired(
        desired(rule={"instructions": "old", "safe": "keep me", "violates": "and me"}), CanonScope()
    )
    new = canon_from_desired(
        desired(rule={"instructions": "new", "safe": "keep me", "violates": "and me"}), CanonScope()
    )
    assert update_input("p1", live, new)["naturalLanguageRule"] == {
        "instructions": "new",
        "safe": "keep me",
        "violates": "and me",
    }


def test_update_input_sends_the_full_scope_and_an_empty_scope_to_clear():
    scoped = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(AGENT,)))
    live = canon_from_desired(desired(), CanonScope())
    new = canon_from_desired(desired(), scoped)
    assert update_input("p1", live, new)["scope"] == {"agents": {"mode": "ONLY", "ids": [AGENT]}}
    assert update_input("p1", new, live)["scope"] == {}


def test_canonical_policies_compare_by_value():
    assert want() == want()
    assert want(status="ACTIVE") != want()
    assert CanonRule(instructions="x") == CanonRule(instructions="x", safe="")
    assert want().status is Status.INACTIVE


SECRET = 'fake\\secret"value-0123456789'


@pytest.fixture
def secret():
    register_secret(SECRET)
    return SECRET


def _assert_clean(error, field):
    text = str(error.value)
    assert SECRET not in text
    assert "value-0123456789" not in text
    assert field in text
    assert "unexpected shape" in text


def test_an_error_for_a_bad_status_does_not_echo_the_server_value(secret):
    with pytest.raises(ApiError) as error:
        canon_from_api(api_node(status=secret))
    _assert_clean(error, "status")


def test_an_error_for_a_bad_source_does_not_echo_the_server_value(secret):
    with pytest.raises(ApiError) as error:
        live_from_api(api_node(source=secret))
    _assert_clean(error, "source")


def test_an_error_for_a_bad_scope_mode_does_not_echo_the_server_value(secret):
    node = api_node(scope={"agents": {"mode": secret, "ids": []}, "tools": None})
    with pytest.raises(ApiError) as error:
        canon_from_api(node)
    _assert_clean(error, "scope.agents.mode")


# M2: identity fields from the server are validated, never coerced.
@pytest.mark.parametrize("bad", [None, 123, "", "   ", ["x"]], ids=repr)
def test_a_policy_id_that_is_not_a_non_empty_string_is_an_api_error(bad):
    with pytest.raises(ApiError, match="invalid fields: id") as error:
        live_from_api(api_node(id=bad))
    assert "None" not in str(error.value) and "123" not in str(error.value)


def test_a_missing_policy_id_is_an_api_error():
    node = {k: v for k, v in api_node().items() if k != "id"}
    with pytest.raises(ApiError, match="missing key 'id'"):
        live_from_api(node)


@pytest.mark.parametrize(
    "ids",
    ["abc", {"a": 1}, 7, [AGENT, 5], [AGENT, None]],
    ids=["string", "dict", "int", "int-member", "null-member"],
)
def test_scope_ids_must_be_a_list_of_strings(ids):
    node = api_node(scope={"agents": {"mode": "ONLY", "ids": ids}, "tools": None})
    with pytest.raises(ApiError, match="invalid fields: scope.agents.ids"):
        canon_from_api(node)


def test_a_bad_scope_ids_error_does_not_echo_the_server_value(secret):
    node = api_node(scope={"agents": None, "tools": {"mode": "ONLY", "ids": secret}})
    with pytest.raises(ApiError) as error:
        canon_from_api(node)
    _assert_clean(error, "scope.tools.ids")
