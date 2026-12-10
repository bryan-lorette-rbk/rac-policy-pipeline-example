import pytest

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.flags import FlagKind
from racpolicy.models import DesiredPolicy, ScopeMode, Source
from racpolicy.normalize import canon_from_api, canon_from_desired, live_from_api
from racpolicy.plan import Action, Origin, build_plan
from racpolicy.snapshot import Snapshot, SnapshotPolicy
from tests.helpers import api_node, policy_data

TENANT = "example.my.rubrik.com"
ID1 = "00000000-0000-4000-8000-000000000001"
ID2 = "00000000-0000-4000-8000-000000000002"
ID3 = "00000000-0000-4000-8000-000000000003"
AGENT = "00000000-0000-4000-8000-0000000000a1"


def want(**overrides):
    scope = overrides.pop("scope", CanonScope())
    return canon_from_desired(DesiredPolicy.model_validate(policy_data(**overrides)), scope)


def live(**overrides):
    return live_from_api(api_node(**overrides))


def managed(key="no-pii", node_id=ID1, baseline=None, **overrides):
    node = api_node(id=node_id, **overrides)
    return SnapshotPolicy(
        id=node_id,
        key=key,
        source=Source.CUSTOM,
        policy=canon_from_api(node),
        baseline=baseline or canon_from_api(node),
    )


def snap(*records):
    return Snapshot(captured_at="2026-12-01T00:00:00Z", tenant=TENANT, policies=tuple(records))


def only_item(plan):
    assert len(plan.items) == 1, plan.items
    return plan.items[0]


def test_a_new_file_with_no_match_is_a_create():
    item = only_item(build_plan({"no-pii": want()}, [], None))
    assert item.action is Action.CREATE
    assert item.policy_id is None and item.key == "no-pii"
    assert item.want == want()
    assert [f.kind for f in item.flags] == [FlagKind.RULE_CHANGED]
    assert not item.needs_overwrite


def test_a_file_whose_name_matches_one_custom_policy_is_adopted():
    item = only_item(build_plan({"no-pii": want()}, [live()], None))
    assert item.action is Action.ADOPT
    assert item.policy_id == ID1
    assert not item.needs_overwrite


def test_adoption_ignores_case_in_the_name():
    plan = build_plan({"k": want(name="NO PII IN PROMPTS")}, [live()], None)
    assert only_item(plan).action is Action.ADOPT


def test_an_adopt_that_changes_settings_needs_overwrite_and_carries_flags():
    plan = build_plan({"no-pii": want(enforcement="BLOCK", status="ACTIVE")}, [live()], None)
    item = only_item(plan)
    assert item.action is Action.ADOPT and item.needs_overwrite
    assert {f.kind for f in item.flags} == {FlagKind.ESCALATION}


def test_a_built_in_policy_with_the_same_name_is_an_error():
    built_in = live(source="BUILT_IN", naturalLanguageRule=None)
    with pytest.raises(ConfigError, match="built-in"):
        build_plan({"no-pii": want()}, [built_in], None)


def test_two_custom_policies_with_the_same_name_is_an_ambiguous_adoption():
    twins = [live(), live(id=ID2)]
    with pytest.raises(ConfigError, match="2 custom policies"):
        build_plan({"no-pii": want()}, twins, None)


def test_a_policy_already_managed_under_another_key_is_not_adopted_twice():
    plan = build_plan(
        {"no-pii": want(), "copy": want()},
        [live()],
        snap(managed(key="no-pii")),
    )
    copy = next(i for i in plan.items if i.key == "copy")
    assert copy.action is Action.CREATE


def test_a_managed_policy_that_matches_is_not_in_the_plan():
    plan = build_plan({"no-pii": want()}, [live()], snap(managed()))
    assert plan.items == () and not plan.has_changes()


def test_a_repo_change_is_an_update_labelled_repo_change():
    plan = build_plan({"no-pii": want(severity="LOW")}, [live()], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.UPDATE and item.origin is Origin.REPO_CHANGE
    assert not item.needs_overwrite
    assert item.policy_id == ID1
    assert FlagKind.PROTECTION_REDUCED in {f.kind for f in item.flags}


def test_tenant_drift_when_the_file_still_equals_the_baseline():
    drifted = live(enforcementType="BLOCK")
    plan = build_plan({"no-pii": want()}, [drifted], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.UPDATE and item.origin is Origin.TENANT_DRIFT
    assert item.needs_overwrite
    assert FlagKind.PROTECTION_REDUCED in {f.kind for f in item.flags}


def test_both_changed_when_the_file_and_the_tenant_each_moved():
    drifted = live(enforcementType="BLOCK")
    plan = build_plan({"no-pii": want(severity="LOW")}, [drifted], snap(managed()))
    item = only_item(plan)
    assert item.origin is Origin.BOTH_CHANGED and item.needs_overwrite


def test_when_the_tenant_moved_to_match_the_file_only_the_baseline_is_refreshed():
    moved = live(enforcementType="BLOCK")
    plan = build_plan({"no-pii": want(enforcement="BLOCK")}, [moved], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.REFRESH
    assert item.want == want(enforcement="BLOCK")
    assert item not in plan.pending()
    assert not plan.has_changes()


def test_a_key_whose_policy_vanished_is_a_recreate_that_needs_overwrite():
    item = only_item(build_plan({"no-pii": want()}, [], snap(managed())))
    assert item.action is Action.RECREATE and item.needs_overwrite
    assert item.old_key is None and item.policy_id == ID1


def test_a_removed_file_is_a_delete():
    item = only_item(build_plan({}, [live()], snap(managed())))
    assert item.action is Action.DELETE
    assert item.policy_id == ID1 and not item.needs_overwrite
    assert [f.field for f in item.flags] == ["delete"]


def test_a_delete_of_a_drifted_policy_still_shows_what_changed_in_the_tenant():
    drifted = live(status="ACTIVE")
    item = only_item(build_plan({}, [drifted], snap(managed())))
    assert item.action is Action.DELETE
    assert item.live.status.value == "ACTIVE" and item.baseline.status.value == "INACTIVE"


def test_a_delete_whose_policy_is_already_gone_is_a_refresh_that_drops_the_record():
    plan = build_plan({}, [], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.REFRESH and item.want is None
    assert not plan.has_changes()


def test_renaming_a_policy_folder_moves_the_key_and_changes_nothing_else():
    plan = build_plan({"renamed": want()}, [live()], snap(managed(key="no-pii")))
    item = only_item(plan)
    assert item.action is Action.REKEY
    assert (item.key, item.old_key, item.policy_id) == ("renamed", "no-pii", ID1)
    assert not item.needs_overwrite


def test_rekey_with_changed_settings_is_a_rekey_and_an_update():
    plan = build_plan({"renamed": want(severity="LOW")}, [live()], snap(managed(key="no-pii")))
    assert sorted(i.action.value for i in plan.items) == ["REKEY", "UPDATE"]
    assert {i.key for i in plan.items} == {"renamed"}


def test_unmanaged_policies_are_listed_and_never_planned():
    stranger = live(id=ID3, name="Created in the UI")
    built_in = live(id=ID2, name="Built-in", source="BUILT_IN", naturalLanguageRule=None)
    plan = build_plan({}, [stranger, built_in], None)
    assert plan.items == ()
    assert {u.name for u in plan.unmanaged} == {"Created in the UI", "Built-in"}
    assert not plan.has_changes()


def test_a_managed_policy_is_not_listed_as_unmanaged():
    plan = build_plan({"no-pii": want()}, [live()], snap(managed()))
    assert plan.unmanaged == ()


def test_scope_is_compared_by_id():
    scoped = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(AGENT,)))
    node = {"agents": {"mode": "ONLY", "ids": [AGENT]}, "tools": None}
    record = managed(scope=node)
    plan = build_plan({"no-pii": want(scope=scoped)}, [live(scope=node)], snap(record))
    assert plan.items == ()


def test_items_are_ordered_deletes_last_and_by_key():
    plan = build_plan(
        {"b-new": want(name="B"), "a-new": want(name="A")},
        [live(id=ID2, name="Old")],
        snap(managed(key="old", node_id=ID2, name="Old")),
    )
    assert [(i.action.value, i.key) for i in plan.items] == [
        ("CREATE", "a-new"),
        ("CREATE", "b-new"),
        ("DELETE", "old"),
    ]


def test_of_filters_by_action():
    plan = build_plan({"a": want(name="A")}, [], snap(managed(key="gone", node_id=ID2)))
    assert [i.key for i in plan.of(Action.CREATE)] == ["a"]
    assert plan.of(Action.RECREATE) == []
    assert [i.key for i in plan.of(Action.REFRESH)] == ["gone"]


@pytest.mark.parametrize("keys", [["no-pii"], []], ids=["file-present", "file-gone"])
def test_a_managed_record_whose_live_policy_is_built_in_is_an_error(keys):
    # Built-ins are never planned. Without this guard a hand-edited or corrupt snapshot
    # that points a key at a built-in's ID planned an UPDATE or a DELETE of that built-in.
    desired = {key: want() for key in keys}
    built_in = live(source="BUILT_IN", naturalLanguageRule=None)
    with pytest.raises(ConfigError, match="built-in"):
        build_plan(desired, [built_in], snap(managed()))


def test_a_precomposed_file_name_does_not_adopt_a_decomposed_live_name():
    # Known gap, carried to the final review: names are matched with casefold() and no
    # Unicode normalization, so a precomposed e-acute (U+00E9) and an e followed by a
    # combining acute accent (U+0301) compare as different names. The file is planned
    # as a CREATE, not an ADOPT, which would create a duplicate policy. This test
    # documents current behavior; it is not the desired behavior. The escapes keep an
    # editor that normalizes text from silently making the two names identical.
    precomposed, decomposed = "Caf\u00e9", "Cafe\u0301"
    assert precomposed != decomposed
    plan = build_plan({"cafe": want(name=precomposed)}, [live(name=decomposed)], None)
    assert only_item(plan).action is Action.CREATE


def test_a_vanished_policy_adopts_a_same_named_custom_policy_with_equal_settings():
    # A previous recreate may have been saved without being recorded.
    saved = live(id=ID2)
    plan = build_plan({"no-pii": want()}, [saved], snap(managed()))
    adopt, refresh = plan.items
    assert adopt.action is Action.ADOPT
    assert adopt.policy_id == ID2 and not adopt.needs_overwrite
    assert refresh.action is Action.REFRESH and refresh.key == "no-pii"
    assert refresh.want is None and refresh.policy_id == ID1
    assert plan.pending() == [adopt] and plan.has_changes()


def test_a_vanished_policy_with_a_same_named_policy_that_differs_stays_a_recreate():
    other = live(id=ID2, severity="LOW")
    plan = build_plan({"no-pii": want()}, [other], snap(managed()))
    item = only_item(plan)
    assert item.action is Action.RECREATE and item.needs_overwrite
    assert [u.id for u in plan.unmanaged] == [ID2]


def test_a_vanished_policy_with_two_equal_same_named_policies_stays_a_recreate():
    twins = [live(id=ID2), live(id=ID3)]
    item = only_item(build_plan({"no-pii": want()}, twins, snap(managed())))
    assert item.action is Action.RECREATE and item.needs_overwrite


def test_a_vanished_policy_never_adopts_a_same_named_built_in():
    built_in = live(id=ID2, source="BUILT_IN", naturalLanguageRule=None)
    item = only_item(build_plan({"no-pii": want()}, [built_in], snap(managed())))
    assert item.action is Action.RECREATE and item.needs_overwrite


# I1: a recreate compares the baseline to the file (spec section 9), and keeps the
# create-time ESCALATION because the tenant currently has nothing.
STRONG = {"status": "ACTIVE", "enforcementType": "BLOCK", "severity": "CRITICAL"}


def _recreate(file_policy, **baseline):
    plan = build_plan({"no-pii": file_policy}, [], snap(managed(**baseline)))
    item = only_item(plan)
    assert item.action is Action.RECREATE and item.needs_overwrite
    assert plan.has_changes()
    return item


def test_a_recreate_that_reduces_protection_carries_those_flags():
    item = _recreate(want(status="INACTIVE", enforcement="MONITOR", severity="LOW"), **STRONG)
    pairs = [(f.kind, f.field) for f in item.flags]
    assert pairs == [
        (FlagKind.PROTECTION_REDUCED, "enforcement"),
        (FlagKind.PROTECTION_REDUCED, "severity"),
        (FlagKind.PROTECTION_REDUCED, "status"),
    ]


def test_a_recreate_with_an_edited_rule_shows_the_baseline_text_as_before():
    item = _recreate(want(rule={"instructions": "Flag nothing."}))
    rule = [f for f in item.flags if f.kind is FlagKind.RULE_CHANGED]
    assert [f.field for f in rule] == ["rule.instructions"]
    assert rule[0].before == "Flag prompts that contain personal data."
    assert rule[0].after == "Flag nothing."


def test_a_recreate_with_an_unchanged_inactive_policy_carries_no_flags():
    assert _recreate(want()).flags == ()


@pytest.mark.parametrize(
    "enforcement", ["BLOCK", "ASK_FALLBACK_TO_BLOCK", "ASK_FALLBACK_TO_MONITOR"]
)
def test_recreating_an_unchanged_active_interrupting_policy_is_an_escalation(enforcement):
    item = _recreate(
        want(status="ACTIVE", enforcement=enforcement), status="ACTIVE", enforcementType=enforcement
    )
    assert [(f.kind, f.field) for f in item.flags] == [(FlagKind.ESCALATION, "enforcement")]


def test_recreating_an_active_monitor_policy_is_not_an_escalation():
    item = _recreate(want(status="ACTIVE"), status="ACTIVE")
    assert item.flags == ()


def test_a_recreate_that_raises_enforcement_carries_one_enforcement_escalation():
    item = _recreate(want(status="ACTIVE", enforcement="BLOCK"), status="ACTIVE")
    pairs = [(f.kind, f.field) for f in item.flags]
    assert pairs == [(FlagKind.ESCALATION, "enforcement")]
    assert "raised" in item.flags[0].detail


def test_a_recreate_that_turns_a_blocking_policy_on_flags_status_and_enforcement():
    item = _recreate(
        want(status="ACTIVE", enforcement="BLOCK"), status="INACTIVE", enforcementType="BLOCK"
    )
    pairs = [(f.kind, f.field) for f in item.flags]
    assert pairs == [(FlagKind.ESCALATION, "enforcement"), (FlagKind.ESCALATION, "status")]


# M3: a folder renamed in the repo and a display name renamed in the tenant.
def test_a_rename_on_both_sides_is_a_rekey_and_a_drifted_update_not_create_and_delete():
    renamed_in_tenant = live(name="Renamed in the UI")
    plan = build_plan({"renamed": want()}, [renamed_in_tenant], snap(managed(key="no-pii")))
    rekey, update = plan.items
    assert (rekey.action, rekey.key, rekey.old_key, rekey.policy_id) == (
        Action.REKEY, "renamed", "no-pii", ID1
    )
    assert update.action is Action.UPDATE and update.key == "renamed"
    assert update.policy_id == ID1
    assert update.origin is Origin.TENANT_DRIFT and update.needs_overwrite
    assert plan.unmanaged == ()
    assert plan.has_changes()


def test_a_file_matching_neither_the_live_nor_the_baseline_name_is_not_rekeyed():
    # The repo renamed both the folder and the display name. The new name matches neither
    # the live name nor the baseline name, so this stays a CREATE + DELETE.
    plan = build_plan({"renamed": want(name="Brand new")}, [live()], snap(managed(key="no-pii")))
    assert sorted(i.action.value for i in plan.items) == ["CREATE", "DELETE"]


def test_baseline_name_matching_never_takes_an_unmanaged_policy():
    stranger = live(id=ID2, name="Stranger")
    plan = build_plan({"renamed": want(name="Stranger")}, [stranger], None)
    item = only_item(plan)
    assert item.action is Action.ADOPT and item.policy_id == ID2


def test_a_baseline_name_match_that_an_unmanaged_policy_also_has_is_ambiguous():
    # The tenant renamed the managed policy and someone created an unrelated policy with
    # the old name. Neither guess is safe: re-keying would rename the managed policy onto
    # the stranger's name, and adopting would take a policy the repo never managed.
    renamed = live(name="Renamed in the UI")
    stranger = live(id=ID2)
    with pytest.raises(ConfigError, match="ambiguous"):
        build_plan({"renamed": want()}, [renamed, stranger], snap(managed(key="no-pii")))


def test_two_orphans_with_the_same_baseline_name_are_not_guessed():
    one = managed(key="old-a", node_id=ID1)
    two = managed(key="old-b", node_id=ID2)
    tenant = [live(id=ID1, name="X"), live(id=ID2, name="Y")]
    plan = build_plan({"renamed": want()}, tenant, snap(one, two))
    assert sorted(i.action.value for i in plan.items) == ["CREATE", "DELETE", "DELETE"]


def test_a_rekey_with_a_baseline_name_that_is_gone_from_the_tenant_is_a_recreate_path():
    # The orphan's policy is gone from the tenant: nothing to re-key to.
    plan = build_plan({"renamed": want()}, [], snap(managed(key="no-pii")))
    assert sorted(i.action.value for i in plan.items) == ["CREATE", "REFRESH"]


def test_a_live_name_match_in_another_file_wins_over_a_baseline_name_match():
    # "a" carries the orphan's old (baseline) name and sorts first; "z" carries its
    # current live name. The live-name re-key must go to "z", whatever the file order.
    tenant = [live(name="Renamed in the UI")]
    files = {"a": want(), "z": want(name="Renamed in the UI")}
    plan = build_plan(files, tenant, snap(managed(key="no-pii")))
    rekey = plan.of(Action.REKEY)
    assert [(i.key, i.policy_id) for i in rekey] == [("z", ID1)]
    assert [i.key for i in plan.of(Action.CREATE)] == ["a"]
