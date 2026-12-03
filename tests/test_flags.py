import pytest

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.flags import (
    ENFORCEMENT_RANK,
    FlagKind,
    delete_flag,
    flags_for_change,
    flags_for_create,
)
from racpolicy.models import DesiredPolicy, Enforcement, ScopeMode
from racpolicy.normalize import canon_from_desired
from tests.helpers import policy_data

A1, A2, A3 = (f"00000000-0000-4000-8000-0000000000a{i}" for i in (1, 2, 3))


def make(**overrides):
    scope = overrides.pop("scope", CanonScope())
    return canon_from_desired(DesiredPolicy.model_validate(policy_data(**overrides)), scope)


def only(*ids):
    return CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=ids))


def all_except(*ids):
    return CanonScope(agents=CanonTarget(mode=ScopeMode.ALL_EXCEPT, ids=ids))


def kinds(before, after):
    return sorted({f.kind.value for f in flags_for_change(before, after)})


def fields(before, after, kind):
    return sorted(f.field for f in flags_for_change(before, after) if f.kind is kind)


def test_no_change_no_flags():
    assert flags_for_change(make(), make()) == []


def test_the_enforcement_rank_orders_the_four_types():
    ranks = [ENFORCEMENT_RANK[e] for e in (
        Enforcement.MONITOR,
        Enforcement.ASK_FALLBACK_TO_MONITOR,
        Enforcement.ASK_FALLBACK_TO_BLOCK,
        Enforcement.BLOCK,
    )]
    assert ranks == [0, 1, 2, 3]


def test_turning_a_policy_off_is_a_weakening():
    assert fields(make(status="ACTIVE"), make(status="INACTIVE"), FlagKind.WEAKENING) == ["status"]
    assert kinds(make(status="ACTIVE"), make(status="INACTIVE")) == ["WEAKENING"]


def test_turning_a_policy_on_is_an_escalation():
    assert kinds(make(status="INACTIVE"), make(status="ACTIVE")) == ["ESCALATION"]


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("BLOCK", "MONITOR", "WEAKENING"),
        ("BLOCK", "ASK_FALLBACK_TO_BLOCK", "WEAKENING"),
        ("ASK_FALLBACK_TO_BLOCK", "ASK_FALLBACK_TO_MONITOR", "WEAKENING"),
        ("ASK_FALLBACK_TO_MONITOR", "MONITOR", "WEAKENING"),
        ("MONITOR", "BLOCK", "ESCALATION"),
        ("MONITOR", "ASK_FALLBACK_TO_MONITOR", "ESCALATION"),
        ("ASK_FALLBACK_TO_MONITOR", "ASK_FALLBACK_TO_BLOCK", "ESCALATION"),
    ],
)
def test_enforcement_moves_follow_the_rank(before, after, expected):
    assert kinds(make(enforcement=before), make(enforcement=after)) == [expected]


def test_removing_a_surface_is_a_weakening_and_adding_one_is_not():
    both = make(monitored_surfaces=["PROMPT", "TOOL_CALL"])
    one = make(monitored_surfaces=["PROMPT"])
    assert fields(both, one, FlagKind.WEAKENING) == ["monitored_surfaces"]
    assert flags_for_change(one, both) == []
    enforced = make(enforced_surfaces=["PROMPT", "TOOL_CALL"])
    assert fields(enforced, make(), FlagKind.WEAKENING) == ["enforced_surfaces"]


def test_lowering_severity_is_a_weakening_and_raising_it_is_not():
    assert fields(make(severity="HIGH"), make(severity="LOW"), FlagKind.WEAKENING) == ["severity"]
    assert flags_for_change(make(severity="LOW"), make(severity="HIGH")) == []


def test_removing_a_category_is_a_weakening_and_adding_one_is_not():
    assert fields(make(categories=["pci"]), make(), FlagKind.WEAKENING) == ["categories"]
    assert flags_for_change(make(), make(categories=["pci"])) == []


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (only(A1, A2), only(A1), "WEAKENING"),
        (only(A1), only(A1, A2), "ESCALATION"),
        (all_except(A1), all_except(A1, A2), "WEAKENING"),
        (all_except(A1, A2), all_except(A1), "ESCALATION"),
        (CanonScope(), only(A1), "WEAKENING"),
        (CanonScope(), all_except(A1), "WEAKENING"),
        (only(A1), CanonScope(), "ESCALATION"),
        (all_except(A1), CanonScope(), "ESCALATION"),
    ],
)
def test_scope_narrowing_and_widening(before, after, expected):
    assert kinds(make(scope=before), make(scope=after)) == [expected]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (only(A1), all_except(A1)),
        (all_except(A1), only(A1)),
        (only(A1, A2), only(A1, A3)),
        (all_except(A1, A2), all_except(A1, A3)),
    ],
)
def test_an_unclassifiable_scope_change_carries_both_flags(before, after):
    assert kinds(make(scope=before), make(scope=after)) == ["ESCALATION", "WEAKENING"]


def test_agents_and_tools_are_classified_independently():
    before = CanonScope(
        agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1,)),
        tools=CanonTarget(mode=ScopeMode.ONLY, ids=("t1",)),
    )
    after = CanonScope(
        agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1, A2)),
        tools=CanonTarget(mode=ScopeMode.ONLY, ids=()),
    )
    flags = flags_for_change(make(scope=before), make(scope=after))
    by_field = {(f.field, f.kind.value) for f in flags}
    assert ("scope.agents", "ESCALATION") in by_field
    assert any(f.field == "scope.tools" for f in flags)


@pytest.mark.parametrize(
    "field",
    ["instructions", "definitions", "safe", "violates"],
)
def test_every_rule_text_field_triggers_rule_changed(field):
    before = make()
    rule = {"instructions": "Flag prompts that contain personal data.", field: "changed"}
    after = make(rule=rule) if field != "instructions" else make(rule={"instructions": "other"})
    assert FlagKind.RULE_CHANGED.value in kinds(before, after)


def test_rule_changed_shows_the_full_before_and_after():
    before = make(rule={"instructions": "old text", "safe": "keep"})
    after = make(rule={"instructions": "new text", "safe": "keep"})
    flag = next(f for f in flags_for_change(before, after) if f.kind is FlagKind.RULE_CHANGED)
    assert flag.field == "rule.instructions"
    assert "old text" in flag.detail and "new text" in flag.detail


def test_changing_an_example_triggers_rule_changed():
    before = make(rule={"instructions": "x"})
    example = {"classification": "VIOLATES", "content": "4111"}
    after = make(rule={"instructions": "x", "examples": [example]})
    assert fields(before, after, FlagKind.RULE_CHANGED) == ["rule.examples"]


def test_a_gutted_rule_is_flagged_even_though_no_enum_changed():
    before = make(rule={"instructions": "Flag any card number in a response."})
    after = make(rule={"instructions": "Flag nothing."})
    assert kinds(before, after) == ["RULE_CHANGED"]


def test_flags_are_sorted_weakenings_first():
    before = make(status="INACTIVE", enforcement="BLOCK", rule={"instructions": "a"})
    after = make(status="ACTIVE", enforcement="MONITOR", rule={"instructions": "b"})
    order = [f.kind.value for f in flags_for_change(before, after)]
    assert order == sorted(order, key=["WEAKENING", "RULE_CHANGED", "ESCALATION"].index)
    assert order[0] == "WEAKENING" and order[-1] == "ESCALATION"


def test_a_new_blocking_active_policy_is_an_escalation_and_shows_its_rule():
    flags = flags_for_create(make(status="ACTIVE", enforcement="BLOCK"))
    assert [f.kind.value for f in flags] == ["RULE_CHANGED", "ESCALATION"]


def test_a_new_inactive_monitor_policy_still_shows_its_rule_but_no_escalation():
    flags = flags_for_create(make())
    assert [f.kind.value for f in flags] == ["RULE_CHANGED"]
    assert "Flag prompts that contain personal data." in flags[0].detail


def test_active_monitor_creation_is_not_an_escalation():
    assert FlagKind.ESCALATION.value not in {
        f.kind.value for f in flags_for_create(make(status="ACTIVE", enforcement="MONITOR"))
    }


def test_a_delete_is_a_weakening_that_explains_what_happens():
    flag = delete_flag()
    assert flag.kind is FlagKind.WEAKENING and flag.field == "delete"
    assert "archive" in flag.detail and "no restore" in flag.detail




def test_rule_flags_carry_before_and_after_as_separate_texts():
    old = "intro\nafter:\nsecret old tail"
    flags = flags_for_change(
        make(rule={"instructions": old}), make(rule={"instructions": "new"})
    )
    flag = next(f for f in flags if f.kind is FlagKind.RULE_CHANGED)
    assert flag.before == old
    assert flag.after == "new"


def test_a_non_rule_flag_has_no_before_or_after():
    flag = delete_flag()
    assert flag.before is None and flag.after is None
    status = flags_for_change(make(status="ACTIVE"), make(status="INACTIVE"))[0]
    assert status.before is None and status.after is None
