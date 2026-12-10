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


def test_turning_a_policy_off_reduces_protection():
    turned_off = fields(make(status="ACTIVE"), make(status="INACTIVE"), FlagKind.PROTECTION_REDUCED)
    assert turned_off == ["status"]
    assert kinds(make(status="ACTIVE"), make(status="INACTIVE")) == ["PROTECTION_REDUCED"]


def test_turning_a_policy_on_is_an_escalation():
    assert kinds(make(status="INACTIVE"), make(status="ACTIVE")) == ["ESCALATION"]


ORDER = ["MONITOR", "ASK_FALLBACK_TO_MONITOR", "ASK_FALLBACK_TO_BLOCK", "BLOCK"]
PAIRS = [(b, a) for b in ORDER for a in ORDER if b != a]


def test_all_twelve_ordered_enforcement_pairs_are_covered():
    assert len(PAIRS) == 12


@pytest.mark.parametrize(("before", "after"), PAIRS, ids=lambda v: v)
def test_enforcement_moves_follow_the_rank(before, after):
    lowered = ORDER.index(after) < ORDER.index(before)
    expected = FlagKind.PROTECTION_REDUCED if lowered else FlagKind.ESCALATION
    flags = flags_for_change(make(enforcement=before), make(enforcement=after))
    assert [(f.kind, f.field) for f in flags] == [(expected, "enforcement")]
    word = "lowered" if expected is FlagKind.PROTECTION_REDUCED else "raised"
    assert flags[0].detail == f"enforcement {word}: {before} -> {after}"


def test_removing_a_surface_reduces_protection_and_adding_one_does_not():
    both = make(monitored_surfaces=["PROMPT", "TOOL_CALL"])
    one = make(monitored_surfaces=["PROMPT"])
    assert fields(both, one, FlagKind.PROTECTION_REDUCED) == ["monitored_surfaces"]
    assert flags_for_change(one, both) == []
    enforced = make(enforced_surfaces=["PROMPT", "TOOL_CALL"])
    assert fields(enforced, make(), FlagKind.PROTECTION_REDUCED) == ["enforced_surfaces"]


def test_lowering_severity_reduces_protection_and_raising_it_does_not():
    lowered = fields(make(severity="HIGH"), make(severity="LOW"), FlagKind.PROTECTION_REDUCED)
    assert lowered == ["severity"]
    assert flags_for_change(make(severity="LOW"), make(severity="HIGH")) == []


def test_removing_a_category_reduces_protection_and_adding_one_does_not():
    assert fields(make(categories=["pci"]), make(), FlagKind.PROTECTION_REDUCED) == ["categories"]
    assert flags_for_change(make(), make(categories=["pci"])) == []


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (only(A1, A2), only(A1), "PROTECTION_REDUCED"),
        (only(A1), only(A1, A2), "ESCALATION"),
        (all_except(A1), all_except(A1, A2), "PROTECTION_REDUCED"),
        (all_except(A1, A2), all_except(A1), "ESCALATION"),
        (CanonScope(), only(A1), "PROTECTION_REDUCED"),
        (CanonScope(), all_except(A1), "PROTECTION_REDUCED"),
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
    assert kinds(make(scope=before), make(scope=after)) == ["ESCALATION", "PROTECTION_REDUCED"]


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
    assert [(f.field, f.kind) for f in flags] == [
        ("scope.tools", FlagKind.PROTECTION_REDUCED),
        ("scope.agents", FlagKind.ESCALATION),
    ]


def tools(mode, *ids):
    return CanonScope(tools=CanonTarget(mode=mode, ids=ids))


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        (tools(ScopeMode.ONLY, "t1"), tools(ScopeMode.ONLY), [FlagKind.PROTECTION_REDUCED]),
        (
            tools(ScopeMode.ONLY, "t1", "t2"),
            tools(ScopeMode.ONLY, "t1"),
            [FlagKind.PROTECTION_REDUCED],
        ),
        (tools(ScopeMode.ONLY, "t1"), tools(ScopeMode.ONLY, "t1", "t2"), [FlagKind.ESCALATION]),
        (tools(ScopeMode.ALL_EXCEPT, "t1"), tools(ScopeMode.ALL_EXCEPT, "t1", "t2"),
         [FlagKind.PROTECTION_REDUCED]),
        (tools(ScopeMode.ALL_EXCEPT, "t1", "t2"), tools(ScopeMode.ALL_EXCEPT, "t1"),
         [FlagKind.ESCALATION]),
        (CanonScope(), tools(ScopeMode.ONLY, "t1"), [FlagKind.PROTECTION_REDUCED]),
        (tools(ScopeMode.ONLY, "t1"), CanonScope(), [FlagKind.ESCALATION]),
        (tools(ScopeMode.ONLY, "t1"), tools(ScopeMode.ALL_EXCEPT, "t1"),
         [FlagKind.PROTECTION_REDUCED, FlagKind.ESCALATION]),
    ],
)
def test_tool_scope_changes_carry_the_exact_field_and_kind(before, after, expected):
    flags = flags_for_change(make(scope=before), make(scope=after))
    assert [(f.field, f.kind) for f in flags] == [("scope.tools", k) for k in expected]


def test_an_only_list_emptied_to_nothing_reduces_protection_for_that_dimension():
    before, after = only(A1), CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=()))
    flags = flags_for_change(make(scope=before), make(scope=after))
    assert [(f.field, f.kind) for f in flags] == [("scope.agents", FlagKind.PROTECTION_REDUCED)]


@pytest.mark.parametrize("field", ["monitored_surfaces", "enforced_surfaces"])
def test_a_surface_swap_reduces_protection_for_that_field_only(field):
    flags = flags_for_change(make(**{field: ["PROMPT"]}), make(**{field: ["TOOL_CALL"]}))
    assert [(f.field, f.kind) for f in flags] == [(field, FlagKind.PROTECTION_REDUCED)]
    assert flags[0].detail == "surface removed: PROMPT"


def test_a_category_swap_reduces_protection_naming_the_removed_category():
    flags = flags_for_change(make(categories=["pci"]), make(categories=["phi"]))
    assert [(f.field, f.kind) for f in flags] == [("categories", FlagKind.PROTECTION_REDUCED)]
    assert flags[0].detail == "category removed: pci"


@pytest.mark.parametrize("field", ["instructions", "definitions", "safe", "violates"])
def test_every_rule_text_field_triggers_rule_changed_on_that_field(field):
    base = "Flag prompts that contain personal data."
    before = make(rule={"instructions": base})
    after = make(rule={"instructions": "other"} if field == "instructions" else
                 {"instructions": base, field: "changed"})
    flags = flags_for_change(before, after)
    assert [(f.field, f.kind) for f in flags] == [(f"rule.{field}", FlagKind.RULE_CHANGED)]
    assert flags[0].after == ("other" if field == "instructions" else "changed")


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


def test_flags_are_sorted_reduced_protection_first():
    before = make(status="INACTIVE", enforcement="BLOCK", rule={"instructions": "a"})
    after = make(status="ACTIVE", enforcement="MONITOR", rule={"instructions": "b"})
    order = [f.kind.value for f in flags_for_change(before, after)]
    assert order == sorted(order, key=["PROTECTION_REDUCED", "RULE_CHANGED", "ESCALATION"].index)
    assert order[0] == "PROTECTION_REDUCED" and order[-1] == "ESCALATION"


CREATE_CASES = [
    (status, enforcement, status == "ACTIVE" and enforcement != "MONITOR")
    for status in ("ACTIVE", "INACTIVE")
    for enforcement in ORDER
]


@pytest.mark.parametrize(("status", "enforcement", "escalates"), CREATE_CASES)
def test_creating_a_policy_escalates_only_when_active_and_interrupting(
    status, enforcement, escalates
):
    flags = flags_for_create(make(status=status, enforcement=enforcement))
    expected = [(FlagKind.RULE_CHANGED, "rule.instructions")]
    if escalates:
        expected.append((FlagKind.ESCALATION, "enforcement"))
    assert [(f.kind, f.field) for f in flags] == expected
    if escalates:
        assert flags[-1].detail == f"created ACTIVE with {enforcement}"


def test_a_new_policy_shows_its_full_rule_as_added_text():
    flags = flags_for_create(make())
    assert flags[0].before == ""
    assert flags[0].after == "Flag prompts that contain personal data."
    assert "Flag prompts that contain personal data." in flags[0].detail


def test_a_delete_reduces_protection_and_explains_what_happens():
    flag = delete_flag()
    assert flag.kind is FlagKind.PROTECTION_REDUCED and flag.field == "delete"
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
