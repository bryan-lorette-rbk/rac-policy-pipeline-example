"""The planner: a pure function over (desired, live, snapshot). No I/O, no clock.

For each managed policy it compares three states: the file, the live policy, and the
snapshot's baseline. Drift means live differs from baseline, which means the tenant
changed outside the pipeline.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from racpolicy.canon import CanonPolicy, LivePolicy
from racpolicy.errors import ConfigError
from racpolicy.flags import (
    Flag,
    delete_flag,
    flags_for_change,
    flags_for_create,
    flags_for_recreate,
)
from racpolicy.models import Source
from racpolicy.snapshot import Snapshot, SnapshotPolicy


class Action(StrEnum):
    CREATE = "CREATE"
    RECREATE = "RECREATE"
    ADOPT = "ADOPT"
    REKEY = "REKEY"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    REFRESH = "REFRESH"  # snapshot bookkeeping only; no API call


class Origin(StrEnum):
    REPO_CHANGE = "repo change"
    TENANT_DRIFT = "tenant drift"
    BOTH_CHANGED = "both changed"


_ORDER = [Action.CREATE, Action.RECREATE, Action.ADOPT, Action.REKEY, Action.UPDATE]
_ORDER += [Action.REFRESH, Action.DELETE]


@dataclass(frozen=True)
class PlanItem:
    key: str
    action: Action
    policy_id: str | None = None
    old_key: str | None = None
    want: CanonPolicy | None = None
    live: CanonPolicy | None = None
    baseline: CanonPolicy | None = None
    origin: Origin | None = None
    needs_overwrite: bool = False
    flags: tuple[Flag, ...] = ()


@dataclass(frozen=True)
class Unmanaged:
    id: str
    name: str
    source: Source


@dataclass(frozen=True)
class Plan:
    items: tuple[PlanItem, ...]
    unmanaged: tuple[Unmanaged, ...]

    def pending(self) -> list[PlanItem]:
        """Everything that needs an API call or a snapshot change a person should see."""
        return [item for item in self.items if item.action is not Action.REFRESH]

    def of(self, action: Action) -> list[PlanItem]:
        return [item for item in self.items if item.action is action]

    def has_changes(self) -> bool:
        return bool(self.pending())


def _origin(want: CanonPolicy, live: CanonPolicy, baseline: CanonPolicy) -> Origin:
    if live == baseline:
        return Origin.REPO_CHANGE
    return Origin.TENANT_DRIFT if want == baseline else Origin.BOTH_CHANGED


def _adopt_candidate(
    key: str, want: CanonPolicy, matches: Sequence[LivePolicy]
) -> LivePolicy | None:
    """The one custom policy this file should adopt, or None. Raises when it is unsafe to guess."""
    if any(m.source is Source.BUILT_IN for m in matches):
        raise ConfigError(
            f"{key}: the name {want.name!r} belongs to a built-in policy; "
            "built-ins cannot be adopted or deployed, so choose another name"
        )
    custom = [m for m in matches if m.source is Source.CUSTOM]
    if len(custom) > 1:
        ids = ", ".join(sorted(m.id for m in custom))
        raise ConfigError(
            f"{key}: adoption is ambiguous, {len(custom)} custom policies "
            f"are named {want.name!r}: {ids}"
        )
    return custom[0] if custom else None


def _settings_item(
    key: str, want: CanonPolicy, current: LivePolicy, baseline: CanonPolicy | None
) -> PlanItem | None:
    """The UPDATE or REFRESH (or nothing) for a policy that exists in the tenant."""
    shared = {"policy_id": current.id, "want": want, "live": current.policy, "baseline": baseline}
    if want == current.policy:
        if baseline is not None and current.policy != baseline:
            return PlanItem(key, Action.REFRESH, **shared)
        return None
    if baseline is None:
        return None
    origin = _origin(want, current.policy, baseline)
    return PlanItem(
        key,
        Action.UPDATE,
        origin=origin,
        needs_overwrite=origin is not Origin.REPO_CHANGE,
        flags=tuple(flags_for_change(current.policy, want)),
        **shared,
    )


def _create_item(key: str, want: CanonPolicy) -> PlanItem:
    return PlanItem(key, Action.CREATE, want=want, flags=tuple(flags_for_create(want)))


def _recreate_item(key: str, want: CanonPolicy, record: SnapshotPolicy) -> PlanItem:
    assert record.baseline is not None  # the snapshot model requires it for a managed record
    return PlanItem(
        key,
        Action.RECREATE,
        policy_id=record.id,
        want=want,
        baseline=record.baseline,
        needs_overwrite=True,
        flags=tuple(flags_for_recreate(record.baseline, want)),
    )


def _adopt_item(key: str, want: CanonPolicy, match: LivePolicy) -> PlanItem:
    differs = want != match.policy
    return PlanItem(
        key,
        Action.ADOPT,
        policy_id=match.id,
        want=want,
        live=match.policy,
        needs_overwrite=differs,
        flags=tuple(flags_for_change(match.policy, want)) if differs else (),
    )


def _rekey_item(key: str, want: CanonPolicy, old: SnapshotPolicy, current: LivePolicy) -> PlanItem:
    return PlanItem(
        key,
        Action.REKEY,
        policy_id=old.id,
        old_key=old.key,
        want=want,
        live=current.policy,
        baseline=old.baseline,
    )


def _removed_item(key: str, record: SnapshotPolicy, current: LivePolicy | None) -> PlanItem:
    """A managed policy whose file is gone: a delete, or just a record to drop."""
    if current is None:
        return PlanItem(key, Action.REFRESH, policy_id=record.id, baseline=record.baseline)
    return PlanItem(
        key,
        Action.DELETE,
        policy_id=record.id,
        live=current.policy,
        baseline=record.baseline,
        flags=(delete_flag(),),
    )


def build_plan(
    desired: Mapping[str, CanonPolicy],
    live: Sequence[LivePolicy],
    snapshot: Snapshot | None,
) -> Plan:
    managed = snapshot.managed() if snapshot else {}
    managed_ids = {record.id for record in managed.values()}
    live_by_id = {item.id: item for item in live}
    for key, record in managed.items():
        found = live_by_id.get(record.id)
        if found is not None and found.source is Source.BUILT_IN:
            raise ConfigError(
                f"{key}: the snapshot manages {record.id}, but that policy is built-in "
                "in the tenant; built-ins are never planned, so check the snapshot"
            )
    unmanaged_by_name: dict[str, list[LivePolicy]] = defaultdict(list)
    for item in live:
        if item.id not in managed_ids:
            unmanaged_by_name[item.policy.name.casefold()].append(item)
    desired_names = {policy.name.casefold() for policy in desired.values()}
    items: list[PlanItem] = []
    claimed: set[str] = set()  # live IDs a file already accounts for

    def orphan_named(name: str) -> SnapshotPolicy | None:
        """A managed policy whose file is gone and whose live name matches: a renamed folder."""
        for record in managed.values():
            current = live_by_id.get(record.id)
            if (
                record.key not in desired
                and record.id not in claimed
                and current is not None
                and current.policy.name.casefold() == name.casefold()
            ):
                return record
        return None

    def orphan_by_baseline(name: str) -> SnapshotPolicy | None:
        """An orphan whose baseline name matches: renamed in both the repo and the tenant.

        Only an unambiguous match is used. If an unmanaged policy also carries the name,
        neither re-keying nor adopting is a safe guess, so the run stops.
        """
        found = [
            record
            for record in managed.values()
            if record.key not in desired
            and record.id not in claimed
            and record.id in live_by_id
            and record.baseline is not None
            and record.baseline.name.casefold() == name.casefold()
            # a file carrying the live name re-keys this record by live name instead
            and live_by_id[record.id].policy.name.casefold() not in desired_names
        ]
        if len(found) != 1:
            return None
        strangers = [m for m in unmanaged_by_name.get(name.casefold(), []) if m.id not in claimed]
        if strangers:
            ids = ", ".join(sorted(m.id for m in strangers))
            raise ConfigError(
                f"the name {name!r} is ambiguous: managed policy {found[0].id} was last "
                f"applied with it and was renamed in the tenant, and unmanaged {ids} "
                "also carries it; rename one of them"
            )
        return found[0]

    for key, want in desired.items():
        record = managed.get(key)
        if record is not None:
            current = live_by_id.get(record.id)
            if current is None:
                # A previous create may have been saved without being recorded.
                saved = [
                    m
                    for m in unmanaged_by_name.get(want.name.casefold(), [])
                    if m.source is Source.CUSTOM and m.id not in claimed
                ]
                if len(saved) == 1 and saved[0].policy == want:
                    claimed.add(saved[0].id)
                    items.append(_adopt_item(key, want, saved[0]))
                    # The old record's policy is gone; drop it so the key has one record.
                    items.append(_removed_item(key, record, None))
                    continue
                items.append(_recreate_item(key, want, record))
                continue
            claimed.add(current.id)
            if item := _settings_item(key, want, current, record.baseline):
                items.append(item)
            continue

        old = orphan_named(want.name) or orphan_by_baseline(want.name)
        if old is not None:
            claimed.add(old.id)
            current = live_by_id[old.id]
            items.append(_rekey_item(key, want, old, current))
            if item := _settings_item(key, want, current, old.baseline):
                items.append(item)
            continue

        match = _adopt_candidate(key, want, unmanaged_by_name.get(want.name.casefold(), []))
        if match is None:
            items.append(_create_item(key, want))
        else:
            claimed.add(match.id)
            items.append(_adopt_item(key, want, match))

    for key, record in managed.items():
        if key not in desired and record.id not in claimed:
            items.append(_removed_item(key, record, live_by_id.get(record.id)))

    unmanaged = tuple(
        Unmanaged(item.id, item.policy.name, item.source)
        for item in sorted(live, key=lambda i: (i.policy.name.casefold(), i.id))
        if item.id not in managed_ids and item.id not in claimed
    )
    ordered = sorted(items, key=lambda i: (_ORDER.index(i.action), i.key))
    return Plan(items=tuple(ordered), unmanaged=unmanaged)
