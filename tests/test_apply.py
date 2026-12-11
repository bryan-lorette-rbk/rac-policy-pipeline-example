import pytest

from racpolicy.apply import apply_plan
from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.models import DesiredPolicy, ScopeMode
from racpolicy.normalize import canon_from_desired, live_from_api
from racpolicy.plan import Action, build_plan
from racpolicy.snapshot import Names, Snapshot, merge_capture
from tests.fake_tenant import FakeTenant
from tests.helpers import policy_data

TENANT = "example.my.rubrik.com"
NOW = "2026-12-01T00:00:00Z"
A1 = "00000000-0000-4000-8000-0000000000a1"
NO_NAMES = Names(agents={}, tools={})


def canon_map(files):
    return {
        key: canon_from_desired(
            DesiredPolicy.model_validate(policy_data(**overrides)), CanonScope()
        )
        for key, overrides in files.items()
    }


def run(fake, files, on_disk=None, *, allow_delete=False, overwrite_drift=False):
    """What the CLI does: observe the tenant, plan, apply. Returns (result, saved snapshots)."""
    live = [live_from_api(node) for node in fake.list_policies()]
    snapshot = merge_capture(on_disk, live, NO_NAMES, TENANT, NOW)
    plan = build_plan(canon_map(files), live, snapshot)
    saved = []
    result = apply_plan(
        fake,
        plan,
        snapshot,
        on_disk,
        NO_NAMES,
        allow_delete=allow_delete,
        overwrite_drift=overwrite_drift,
        save=saved.append,
        now=lambda: NOW,
    )
    return result, saved


def many(count):
    return {f"p-{i:03d}": {"name": f"Policy {i:03d}"} for i in range(count)}


def test_a_new_policy_is_created_and_recorded_as_managed():
    fake = FakeTenant()
    result, saved = run(fake, {"no-pii": {}})
    assert result.exit_code == 0
    assert [(o.key, o.action, o.ok) for o in result.outcomes] == [
        ("no-pii", Action.CREATE, True)
    ]
    (record,) = result.snapshot.policies
    assert record.key == "no-pii" and record.id in fake.policies
    assert record.baseline == record.policy == canon_map({"no-pii": {}})["no-pii"]
    assert len(saved) == 1


def test_101_creates_run_as_two_batches_and_the_snapshot_is_saved_after_each():
    fake = FakeTenant()
    result, saved = run(fake, many(101))
    assert fake.create_batches == [100, 1]
    assert len(saved) == 2
    assert len(saved[0].managed()) == 100
    assert len(saved[1].managed()) == 101
    assert result.exit_code == 0


def test_a_crash_between_batches_leaves_the_first_batch_recorded_on_disk():
    """The save callback is the only thing that reaches disk. If the process dies on the
    second batch, what was saved after the first batch is all a rerun has to go on."""

    class Crash(BaseException):
        """Not an Exception, so nothing in apply can swallow it, like a killed process."""

    fake = FakeTenant()
    real_create = fake.create_policies

    def crash_on_second_call(items):
        if len(fake.create_batches) == 1:
            raise Crash
        return real_create(items)

    fake.create_policies = crash_on_second_call
    live = []
    snapshot = merge_capture(None, live, NO_NAMES, TENANT, NOW)
    plan = build_plan(canon_map(many(101)), live, snapshot)
    on_disk = []
    with pytest.raises(Crash):
        apply_plan(
            fake,
            plan,
            snapshot,
            None,
            NO_NAMES,
            allow_delete=False,
            overwrite_drift=False,
            save=on_disk.append,
            now=lambda: NOW,
        )
    assert len(on_disk) == 1
    assert len(on_disk[0].managed()) == 100
    assert len(fake.policies) == 100


def test_a_failed_second_batch_keeps_the_first_hundred_and_a_rerun_finishes():
    fake = FakeTenant()
    fake.fail_create_after = {2: 0}
    first, _ = run(fake, many(101))
    assert first.exit_code == 1
    assert len(first.snapshot.managed()) == 100
    assert [o.ok for o in first.outcomes].count(False) == 1

    fake.fail_create_after = {}
    second, _ = run(fake, many(101), on_disk=first.snapshot)
    assert second.exit_code == 0
    assert fake.create_batches == [100, 1, 1]
    assert len(fake.policies) == 101
    assert len(second.snapshot.managed()) == 101


def test_a_create_call_that_fails_after_saving_some_is_recovered_by_name():
    fake = FakeTenant()
    fake.fail_create_after = {1: 2}
    result, _ = run(fake, many(4))
    assert result.exit_code == 1
    assert len(fake.policies) == 2
    assert sorted(result.snapshot.managed()) == ["p-000", "p-001"]
    done = [o for o in result.outcomes if o.ok]
    lost = [o for o in result.outcomes if not o.ok]
    assert len(done) == 2 and all("recovered" in o.message for o in done)
    assert len(lost) == 2 and all("create failed" in o.message for o in lost)


def test_one_rejected_item_does_not_stop_the_others():
    fake = FakeTenant()
    fake.reject_names = {"Bad": "name is not allowed"}
    files = {"a": {"name": "Good"}, "b": {"name": "Bad"}, "c": {"name": "Fine"}}
    result, _ = run(fake, files)
    assert result.exit_code == 1
    assert sorted(result.snapshot.managed()) == ["a", "c"]
    (bad,) = result.failed
    assert bad.key == "b"
    assert "INVALID_INPUT" in bad.message and "name is not allowed" in bad.message


def test_an_update_sends_only_the_changed_fields_and_moves_the_baseline():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    second, _ = run(fake, {"no-pii": {"severity": "LOW"}}, on_disk=first.snapshot)
    assert fake.update_batches == [[{"policyId": policy_id, "severity": "LOW"}]]
    assert second.exit_code == 0
    assert second.snapshot.managed()["no-pii"].baseline.severity.value == "LOW"


def test_a_run_with_nothing_to_do_makes_no_writes_and_saves_nothing():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    second, saved = run(fake, {"no-pii": {}}, on_disk=first.snapshot)
    assert second.exit_code == 0 and second.outcomes == ()
    assert saved == []
    assert fake.create_batches == [1] and fake.update_batches == []


def test_tenant_drift_is_skipped_until_overwrite_drift_is_passed():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    fake.policies[policy_id]["enforcementType"] = "BLOCK"  # someone changed it in the UI

    skipped, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot)
    assert skipped.exit_code == 1
    assert [s.reason for s in skipped.skipped] == ["needs --overwrite-drift"]
    assert fake.update_batches == []
    assert fake.policies[policy_id]["enforcementType"] == "BLOCK"

    forced, _ = run(
        fake, {"no-pii": {}}, on_disk=skipped.snapshot, overwrite_drift=True
    )
    assert forced.exit_code == 0 and forced.skipped == ()
    assert fake.policies[policy_id]["enforcementType"] == "MONITOR"


def test_a_policy_removed_from_the_tenant_is_recreated_only_with_overwrite_drift():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (old_id,) = fake.policies
    del fake.policies[old_id]

    skipped, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot)
    assert skipped.exit_code == 1 and fake.policies == {}

    forced, _ = run(
        fake, {"no-pii": {}}, on_disk=skipped.snapshot, overwrite_drift=True
    )
    (new_id,) = fake.policies
    assert new_id != old_id
    assert {r.id for r in forced.snapshot.policies} == {new_id}
    assert forced.snapshot.managed()["no-pii"].id == new_id


def test_adopting_a_matching_policy_writes_nothing_and_records_the_key():
    fake = FakeTenant()
    node = fake.add_policy()
    result, _ = run(fake, {"no-pii": {}})
    assert result.exit_code == 0
    assert fake.create_batches == [] and fake.update_batches == []
    record = result.snapshot.managed()["no-pii"]
    assert record.id == node["id"] and record.baseline == record.policy


def test_adopting_a_policy_with_different_settings_needs_overwrite_drift():
    fake = FakeTenant()
    node = fake.add_policy(enforcementType="BLOCK")
    skipped, _ = run(fake, {"no-pii": {}})
    assert skipped.exit_code == 1 and skipped.snapshot.managed() == {}
    assert fake.update_batches == []

    forced, _ = run(fake, {"no-pii": {}}, overwrite_drift=True)
    assert forced.exit_code == 0
    assert fake.update_batches == [
        [{"policyId": node["id"], "enforcementType": "MONITOR"}]
    ]
    assert forced.snapshot.managed()["no-pii"].id == node["id"]


def test_renaming_a_folder_moves_the_key_and_makes_no_api_write():
    fake = FakeTenant()
    first, _ = run(fake, {"old-key": {}})
    second, _ = run(fake, {"new-key": {}}, on_disk=first.snapshot)
    assert second.exit_code == 0
    assert list(second.snapshot.managed()) == ["new-key"]
    assert second.snapshot.managed()["new-key"].id == first.snapshot.managed()["old-key"].id
    assert fake.create_batches == [1]
    assert fake.update_batches == [] and fake.delete_batches == []


def test_a_tenant_change_that_matches_the_file_only_refreshes_the_baseline():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    fake.policies[policy_id]["status"] = "ACTIVE"
    second, saved = run(
        fake, {"no-pii": {"status": "ACTIVE"}}, on_disk=first.snapshot
    )
    assert second.exit_code == 0 and second.refreshed == 1
    assert second.snapshot.managed()["no-pii"].baseline.status.value == "ACTIVE"
    assert fake.update_batches == []
    assert len(saved) == 1


def test_a_delete_needs_allow_delete_and_drift_does_not_matter():
    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (policy_id,) = fake.policies
    fake.policies[policy_id]["status"] = "ACTIVE"  # drifted, and the file is now gone

    skipped, _ = run(fake, {}, on_disk=first.snapshot)
    assert skipped.exit_code == 1
    assert [s.reason for s in skipped.skipped] == ["needs --allow-delete"]
    assert policy_id in fake.policies

    done, _ = run(fake, {}, on_disk=skipped.snapshot, allow_delete=True)
    assert done.exit_code == 0
    assert fake.delete_batches == [[policy_id]]
    assert fake.policies == {} and done.snapshot.managed() == {}


def test_unmanaged_and_built_in_policies_are_never_touched():
    fake = FakeTenant()
    stranger = fake.add_policy(name="Created in the UI")
    built_in = fake.add_policy(name="Built-in", source="BUILT_IN", naturalLanguageRule=None)
    result, _ = run(
        fake, {"no-pii": {}}, allow_delete=True, overwrite_drift=True
    )
    assert result.exit_code == 0
    assert stranger["id"] in fake.policies and built_in["id"] in fake.policies
    assert fake.delete_batches == [] and fake.update_batches == []
    by_id = result.snapshot.by_id()
    assert by_id[stranger["id"]].key is None
    assert by_id[built_in["id"]].key is None


def test_a_denied_enforcement_change_fails_only_that_item():
    fake = FakeTenant()
    files = {"a": {"name": "A"}, "b": {"name": "B"}}
    first, _ = run(fake, files)
    fake.deny_enforcement = True
    changed = {"a": {"name": "A", "enforcement": "BLOCK"}, "b": {"name": "B", "severity": "LOW"}}
    second, _ = run(fake, changed, on_disk=first.snapshot)
    assert second.exit_code == 1
    (bad,) = second.failed
    assert bad.key == "a" and "PERMISSION_DENIED" in bad.message
    managed = second.snapshot.managed()
    assert managed["b"].baseline.severity.value == "LOW"
    assert managed["a"].baseline.enforcement.value == "MONITOR"


def test_scope_names_are_recorded_for_readability():
    fake = FakeTenant(agents={A1: "Finance Assistant"})
    scope = CanonScope(agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1,)))
    want = canon_from_desired(DesiredPolicy.model_validate(policy_data()), scope)
    plan = build_plan({"no-pii": want}, [], None)
    result = apply_plan(
        fake,
        plan,
        Snapshot(captured_at=NOW, tenant=TENANT),
        None,
        Names(agents={A1: "Finance Assistant"}, tools={}),
        allow_delete=False,
        overwrite_drift=False,
        save=lambda snapshot: None,
        now=lambda: NOW,
    )
    record = result.snapshot.managed()["no-pii"]
    assert record.scope_names.agents == {A1: "Finance Assistant"}
    assert record.baseline_scope_names.agents == {A1: "Finance Assistant"}
    assert fake.policies[record.id]["scope"]["agents"] == {"mode": "ONLY", "ids": [A1]}


def test_recovery_does_not_claim_one_saved_policy_for_two_items_with_the_same_name():
    fake = FakeTenant()
    fake.fail_create_after = {1: 1}
    result, _ = run(fake, {"a": {"name": "Same"}, "b": {"name": "Same"}})
    assert result.exit_code == 1
    assert len(fake.policies) == 1
    assert result.snapshot.managed() == {}
    assert [o.ok for o in result.outcomes] == [False, False]


def assert_no_duplicate_keys(saved):
    for snapshot in saved:
        Snapshot.model_validate(snapshot.model_dump())
        keys = [r.key for r in snapshot.policies if r.key]
        assert len(keys) == len(set(keys)), keys


def assert_adopted_after_a_lost_recreate(fake, second, old_id):
    creates_before = list(fake.create_batches)
    third, saved = run(fake, {"no-pii": {}}, on_disk=second.snapshot, overwrite_drift=True)
    assert third.exit_code == 0
    assert fake.create_batches == creates_before
    assert_no_duplicate_keys(saved)
    (new_id,) = fake.policies
    assert [n["name"] for n in fake.policies.values()] == ["No PII in prompts"]
    keyed = [r for r in third.snapshot.policies if r.key == "no-pii"]
    assert [r.id for r in keyed] == [new_id]
    assert old_id not in {r.id for r in third.snapshot.policies}


def test_a_recreate_that_was_saved_but_not_recorded_is_adopted_not_duplicated():
    from racpolicy.client import ItemResult

    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (old_id,) = fake.policies
    del fake.policies[old_id]

    real_create = fake.create_policies

    def saved_but_no_id(items):
        # The server saves the policy, but the response carries no id to record.
        return [ItemResult(r.index, None, True, None, None) for r in real_create(items)]

    fake.create_policies = saved_but_no_id
    second, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot, overwrite_drift=True)
    assert second.exit_code == 1 and len(fake.policies) == 1

    fake.create_policies = real_create
    assert_adopted_after_a_lost_recreate(fake, second, old_id)


def test_a_recreate_saved_before_an_error_with_failed_recovery_is_adopted_not_duplicated():
    from racpolicy.errors import ApiError

    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    (old_id,) = fake.policies
    del fake.policies[old_id]

    real_create = fake.create_policies
    real_list = fake.list_policies

    def saved_then_error(items):
        real_create(items)
        raise ApiError("create failed after saving")

    def failing_recovery(*, names=None, sources=None):
        if names:
            raise ApiError("recovery listing failed")
        return real_list(names=names, sources=sources)

    fake.create_policies = saved_then_error
    fake.list_policies = failing_recovery
    second, _ = run(fake, {"no-pii": {}}, on_disk=first.snapshot, overwrite_drift=True)
    assert second.exit_code == 1 and len(fake.policies) == 1
    assert second.snapshot.managed()["no-pii"].id == old_id

    fake.create_policies = real_create
    fake.list_policies = real_list
    assert_adopted_after_a_lost_recreate(fake, second, old_id)


def test_an_update_with_an_empty_payload_never_advances_the_baseline(monkeypatch):
    # The planner says the file differs from live, so an empty payload means update_input
    # and the planner disagree. Recording baseline=want would hide a change never written.
    import racpolicy.apply as apply_module
    from racpolicy.errors import PipelineError

    fake = FakeTenant()
    first, _ = run(fake, {"no-pii": {}})
    monkeypatch.setattr(apply_module, "update_input", lambda *args: None)
    saved = []
    with pytest.raises(PipelineError, match="no-pii: the plan says it differs"):
        live = [live_from_api(node) for node in fake.list_policies()]
        snapshot = merge_capture(first.snapshot, live, NO_NAMES, TENANT, NOW)
        plan = build_plan(canon_map({"no-pii": {"severity": "LOW"}}), live, snapshot)
        apply_plan(
            fake, plan, snapshot, first.snapshot, NO_NAMES,
            allow_delete=False, overwrite_drift=False, save=saved.append, now=lambda: NOW,
        )
    assert fake.update_batches == []
    for written in saved:
        assert written.managed()["no-pii"].baseline.severity.value == "HIGH"
