import pytest
import yaml

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.models import ScopeMode
from racpolicy.normalize import canon_from_api, live_from_api
from racpolicy.snapshot import (
    Names,
    ScopeNames,
    Snapshot,
    SnapshotPolicy,
    capture_names,
    load_snapshot,
    merge_capture,
    names_for,
    save_snapshot,
)
from tests.fake_tenant import FakeTenant
from tests.helpers import api_node

TENANT = "example.my.rubrik.com"
NOW = "2026-12-01T10:00:00Z"
A1 = "00000000-0000-4000-8000-0000000000a1"


def record(node=None, **fields):
    node = node or api_node()
    base = {
        "id": node["id"],
        "source": node["source"],
        "policy": canon_from_api(node),
    }
    base.update(fields)
    return SnapshotPolicy(**base)


def managed(node=None, key="no-pii"):
    node = node or api_node()
    return record(node, key=key, baseline=canon_from_api(node))


def snapshot(*records):
    return Snapshot(captured_at=NOW, tenant=TENANT, policies=tuple(records))


def test_save_and_load_round_trip(tmp_path):
    scoped = api_node(
        id="00000000-0000-4000-8000-000000000002",
        name="Scoped",
        scope={"agents": {"mode": "ONLY", "ids": [A1]}, "tools": None},
    )
    node_scope = canon_from_api(scoped).scope
    names = names_for(node_scope, {A1: "Finance Assistant"}, {})
    original = snapshot(
        managed(),
        record(scoped, key="scoped", baseline=canon_from_api(scoped), scope_names=names),
        record(api_node(id="00000000-0000-4000-8000-000000000003", source="BUILT_IN")),
    )
    path = tmp_path / "state" / "dev.snapshot.yaml"
    save_snapshot(path, original)
    loaded = load_snapshot(path, TENANT)
    assert loaded == original
    assert "Finance Assistant" in path.read_text()


def test_save_is_deterministic_and_sorted(tmp_path):
    first = managed(api_node(id="00000000-0000-4000-8000-00000000000b"), key="zeta")
    second = managed(api_node(id="00000000-0000-4000-8000-00000000000a", name="A"), key="alpha")
    unmanaged = record(api_node(id="00000000-0000-4000-8000-000000000001", name="U"))
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(first, unmanaged, second))
    once = path.read_bytes()
    save_snapshot(path, snapshot(second, first, unmanaged))
    assert path.read_bytes() == once
    text = once.decode()
    unmanaged_id = "id: 00000000-0000-4000-8000-000000000001"
    assert text.index("key: alpha") < text.index("key: zeta") < text.index(unmanaged_id)
    assert text.startswith("# Generated")


def test_a_missing_snapshot_is_none(tmp_path):
    assert load_snapshot(tmp_path / "nope.yaml", TENANT) is None


def test_a_wrong_tenant_is_an_error(tmp_path):
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(managed()))
    with pytest.raises(ConfigError, match="tenant"):
        load_snapshot(path, "other.my.rubrik.com")


def test_duplicate_keys_are_errors(tmp_path):
    path = tmp_path / "s.yaml"
    other = api_node(id="00000000-0000-4000-8000-000000000002", name="Other")
    save_snapshot(path, snapshot(managed(), managed(other, key="no-pii")))
    with pytest.raises(ConfigError, match="duplicate key"):
        load_snapshot(path, TENANT)


def test_duplicate_ids_are_errors(tmp_path):
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(managed(), managed(key="other-key")))
    with pytest.raises(ConfigError, match="duplicate id"):
        load_snapshot(path, TENANT)


def edit_saved(tmp_path, record_, change):
    """Save a valid snapshot, then hand-edit the record the way a person could."""
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(record_))
    data = yaml.safe_load(path.read_text())
    change(data["policies"][0])
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


def test_a_managed_record_needs_a_baseline(tmp_path):
    path = edit_saved(tmp_path, managed(), lambda r: r.pop("baseline"))
    with pytest.raises(ConfigError, match="baseline"):
        load_snapshot(path, TENANT)


def test_a_managed_record_must_be_custom(tmp_path):
    path = edit_saved(tmp_path, managed(), lambda r: r.update(source="BUILT_IN"))
    with pytest.raises(ConfigError, match="CUSTOM"):
        load_snapshot(path, TENANT)


def test_an_unmanaged_record_may_not_carry_a_baseline(tmp_path):
    baseline = canon_from_api(api_node()).model_dump(mode="json", exclude_none=True)
    path = edit_saved(tmp_path, record(), lambda r: r.update(baseline=baseline))
    with pytest.raises(ConfigError, match="baseline"):
        load_snapshot(path, TENANT)


def test_a_hand_edited_bad_key_is_a_readable_error(tmp_path):
    path = tmp_path / "s.yaml"
    save_snapshot(path, snapshot(managed()))
    path.write_text(path.read_text().replace("key: no-pii", "key: No_Pii"))
    with pytest.raises(ConfigError) as error:
        load_snapshot(path, TENANT)
    assert str(path) in str(error.value)
    assert "key" in str(error.value)


def test_names_for_keeps_only_ids_in_the_scope():
    scope = CanonScope(
        agents=CanonTarget(mode=ScopeMode.ONLY, ids=(A1,)),
        tools=CanonTarget(mode=ScopeMode.ALL_EXCEPT, ids=("t1", "t-gone")),
    )
    names = names_for(scope, {A1: "Finance", "other": "x"}, {"t1": "search"})
    assert names == ScopeNames(agents={A1: "Finance"}, tools={"t1": "search"})


def test_capture_names_looks_up_only_ids_that_are_used():
    fake = FakeTenant(agents={A1: "Finance"}, tools={"t1": "search"})
    scoped = api_node(scope={"agents": {"mode": "ONLY", "ids": [A1]}, "tools": None})
    names = capture_names(fake, [live_from_api(scoped)])
    assert names == Names(agents={A1: "Finance"}, tools={})
    assert fake.calls == ["find_agents_by_id"]


def test_capture_names_makes_no_calls_when_nothing_is_scoped():
    fake = FakeTenant()
    assert capture_names(fake, [live_from_api(api_node())]) == Names(agents={}, tools={})
    assert fake.calls == []


def test_merge_capture_creates_unmanaged_records_on_first_run():
    live = [live_from_api(api_node())]
    merged = merge_capture(None, live, Names({}, {}), TENANT, NOW)
    assert [(r.key, r.baseline) for r in merged.policies] == [(None, None)]
    assert merged.tenant == TENANT and merged.captured_at == NOW


def test_merge_capture_refreshes_policy_but_never_the_baseline_or_key():
    old_node = api_node()
    previous = snapshot(managed(old_node))
    changed = api_node(status="ACTIVE")
    merged = merge_capture(previous, [live_from_api(changed)], Names({}, {}), TENANT, NOW)
    only = merged.policies[0]
    assert only.key == "no-pii"
    assert only.policy.status.value == "ACTIVE"
    assert only.baseline == canon_from_api(old_node)
    assert only.baseline.status.value == "INACTIVE"


def test_merge_capture_adds_new_and_drops_vanished_unmanaged_but_keeps_managed():
    kept = managed()
    vanished_unmanaged = record(api_node(id="00000000-0000-4000-8000-0000000000ff", name="Gone"))
    previous = snapshot(kept, vanished_unmanaged)
    new = api_node(id="00000000-0000-4000-8000-000000000009", name="New")
    merged = merge_capture(previous, [live_from_api(new)], Names({}, {}), TENANT, NOW)
    by_id = merged.by_id()
    assert set(by_id) == {kept.id, new["id"]}
    assert by_id[kept.id].key == "no-pii"
    assert by_id[new["id"]].key is None


def test_merge_capture_keeps_the_scope_names_of_the_baseline():
    scoped = api_node(scope={"agents": {"mode": "ONLY", "ids": [A1]}, "tools": None})
    scope = canon_from_api(scoped).scope
    names = names_for(scope, {A1: "Finance"}, {})
    previous = snapshot(
        record(scoped, key="s", baseline=canon_from_api(scoped), baseline_scope_names=names)
    )
    merged = merge_capture(
        previous, [live_from_api(scoped)], Names(agents={A1: "Renamed"}, tools={}), TENANT, NOW
    )
    only = merged.policies[0]
    assert only.scope_names.agents == {A1: "Renamed"}
    assert only.baseline_scope_names.agents == {A1: "Finance"}
