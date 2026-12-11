"""Execute a plan. The snapshot is rewritten after every batch, so a run that stops
part-way leaves a snapshot that already knows about everything it finished."""

from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from racpolicy.canon import CanonPolicy, LivePolicy
from racpolicy.client import MAX_BATCH, ItemResult
from racpolicy.errors import ApiError, PipelineError
from racpolicy.models import Source
from racpolicy.normalize import create_input, live_from_api, update_input
from racpolicy.plan import Action, Plan, PlanItem
from racpolicy.snapshot import Names, Snapshot, SnapshotPolicy, names_for


@dataclass(frozen=True)
class Outcome:
    key: str
    action: Action
    ok: bool
    message: str


@dataclass(frozen=True)
class Skipped:
    item: PlanItem
    reason: str


@dataclass(frozen=True)
class ApplyResult:
    snapshot: Snapshot
    outcomes: tuple[Outcome, ...]
    skipped: tuple[Skipped, ...]
    refreshed: int

    @property
    def failed(self) -> list[Outcome]:
        return [outcome for outcome in self.outcomes if not outcome.ok]

    @property
    def exit_code(self) -> int:
        return 1 if self.failed or self.skipped else 0


def _skip_reason(item: PlanItem, allow_delete: bool, overwrite_drift: bool) -> str | None:
    if item.action is Action.DELETE and not allow_delete:
        return "needs --allow-delete"
    if item.needs_overwrite and not overwrite_drift:
        return "needs --overwrite-drift"
    return None


def _batches(items: Sequence[PlanItem]) -> Iterator[list[PlanItem]]:
    for start in range(0, len(items), MAX_BATCH):
        yield list(items[start : start + MAX_BATCH])


def _failure(result: ItemResult) -> str:
    return f"{result.error_type or 'ERROR'}: {result.error_message or 'no message'}"


class _State:
    """The working snapshot. flush() saves it, but only when it differs from what is on disk."""

    def __init__(
        self,
        snapshot: Snapshot,
        on_disk: Snapshot | None,
        names: Names,
        save: Callable[[Snapshot], None],
        now: Callable[[], str],
    ) -> None:
        self.snapshot = snapshot
        self._records = {record.id: record for record in snapshot.policies}
        self._saved = {record.id: record for record in on_disk.policies} if on_disk else {}
        self._names = names
        self._save = save
        self._now = now

    def get(self, policy_id: str | None) -> SnapshotPolicy | None:
        return self._records.get(policy_id) if policy_id else None

    def knows(self, policy_id: str) -> bool:
        return policy_id in self._records

    def put(self, record: SnapshotPolicy) -> None:
        self._records[record.id] = record

    def drop(self, policy_id: str | None) -> None:
        if policy_id:
            self._records.pop(policy_id, None)

    def managed_record(self, key: str, policy_id: str, want: CanonPolicy) -> SnapshotPolicy:
        """A managed record whose policy and baseline are both the state just written."""
        scope_names = names_for(want.scope, self._names.agents, self._names.tools)
        return SnapshotPolicy(
            id=policy_id,
            key=key,
            source=Source.CUSTOM,
            policy=want,
            scope_names=scope_names,
            baseline=want,
            baseline_scope_names=scope_names,
        )

    def flush(self) -> None:
        if self._records == self._saved:
            return
        self.snapshot = self.snapshot.model_copy(
            update={"captured_at": self._now(), "policies": tuple(self._records.values())}
        )
        self._save(self.snapshot)
        self._saved = dict(self._records)


def _bookkeep(state: _State, items: Sequence[PlanItem], outcomes: list[Outcome]) -> int:
    """Changes that need no API call. Returns how many baselines were refreshed."""
    refreshed = 0
    for item in items:
        if item.action is Action.REKEY:
            record = state.get(item.policy_id)
            if record is not None:
                state.put(record.model_copy(update={"key": item.key}))
            message = f"key moved from {item.old_key}"
            outcomes.append(Outcome(item.key, item.action, True, message))
        elif item.action is Action.REFRESH:
            if item.want is None:
                state.drop(item.policy_id)
            else:
                assert item.policy_id is not None
                state.put(state.managed_record(item.key, item.policy_id, item.want))
            refreshed += 1
        elif item.action is Action.ADOPT and not item.needs_overwrite:
            assert item.policy_id is not None and item.want is not None
            state.put(state.managed_record(item.key, item.policy_id, item.want))
            outcomes.append(Outcome(item.key, item.action, True, "adopted"))
    return refreshed


def _record_created(
    state: _State, item: PlanItem, policy_id: str, outcomes: list[Outcome], message: str
) -> None:
    assert item.want is not None
    if item.action is Action.RECREATE:
        state.drop(item.policy_id)
    state.put(state.managed_record(item.key, policy_id, item.want))
    outcomes.append(Outcome(item.key, item.action, True, message))


def _recover_creates(
    client: Any, state: _State, batch: list[PlanItem], error: ApiError, outcomes: list[Outcome]
) -> None:
    """The call failed, but items before the failure may have been saved. Find them by name."""
    found: dict[str, list[LivePolicy]] = defaultdict(list)
    try:
        names = [item.want.name for item in batch if item.want is not None]
        for node in client.list_policies(names=names, sources=["CUSTOM"]):
            live = live_from_api(node)
            if not state.knows(live.id):
                found[live.policy.name.casefold()].append(live)
    except ApiError:
        found.clear()
    wanted = [item.want.name.casefold() for item in batch if item.want is not None]
    for item in batch:
        assert item.want is not None
        folded = item.want.name.casefold()
        matches = found.get(folded, [])
        # Two items sharing a name cannot be told apart, so neither is claimed.
        if wanted.count(folded) == 1 and len(matches) == 1 and matches[0].policy == item.want:
            message = "created (recovered after an error)"
            _record_created(state, item, matches[0].id, outcomes, message)
        else:
            outcomes.append(Outcome(item.key, item.action, False, str(error)))


def _create_batch(
    client: Any, state: _State, batch: list[PlanItem], outcomes: list[Outcome]
) -> None:
    inputs = [create_input(item.want) for item in batch if item.want is not None]
    try:
        results = client.create_policies(inputs)
    except ApiError as error:
        _recover_creates(client, state, batch, error, outcomes)
    else:
        for item, result in zip(batch, results, strict=True):
            if result.ok and result.policy_id:
                _record_created(state, item, result.policy_id, outcomes, "created")
            else:
                outcomes.append(Outcome(item.key, item.action, False, _failure(result)))
    state.flush()


def _update_batch(
    client: Any, state: _State, batch: list[PlanItem], outcomes: list[Outcome]
) -> None:
    payloads: list[dict[str, Any]] = []
    sending: list[PlanItem] = []
    for item in batch:
        assert item.policy_id is not None and item.live is not None and item.want is not None
        payload = update_input(item.policy_id, item.live, item.want)
        if payload is None:
            # The planner only sends items whose file differs from live, so an empty
            # payload is a bug. Recording baseline=want here would hide a change that
            # was never written; stop before this batch sends anything.
            raise PipelineError(
                f"{item.key}: the plan says it differs from the tenant, but no update "
                "fields were found; nothing was sent and its baseline was not changed"
            )
        payloads.append(payload)
        sending.append(item)
    if sending:
        try:
            results = client.update_policies(payloads)
        except ApiError as error:
            outcomes.extend(Outcome(i.key, i.action, False, str(error)) for i in sending)
        else:
            for item, result in zip(sending, results, strict=True):
                if result.ok:
                    assert item.policy_id is not None and item.want is not None
                    state.put(state.managed_record(item.key, item.policy_id, item.want))
                    verb = "updated" if item.action is Action.UPDATE else "adopted and updated"
                    outcomes.append(Outcome(item.key, item.action, True, verb))
                else:
                    outcomes.append(Outcome(item.key, item.action, False, _failure(result)))
    state.flush()


def _delete_batch(
    client: Any, state: _State, batch: list[PlanItem], outcomes: list[Outcome]
) -> None:
    ids = [item.policy_id for item in batch if item.policy_id is not None]
    try:
        results = client.delete_policies(ids)
    except ApiError as error:
        outcomes.extend(Outcome(i.key, i.action, False, str(error)) for i in batch)
    else:
        for item, result in zip(batch, results, strict=True):
            if result.ok:
                state.drop(item.policy_id)
                outcomes.append(Outcome(item.key, item.action, True, "deleted (archived)"))
            else:
                outcomes.append(Outcome(item.key, item.action, False, _failure(result)))
    state.flush()


def apply_plan(
    client: Any,
    plan: Plan,
    snapshot: Snapshot,
    on_disk: Snapshot | None,
    names: Names,
    *,
    allow_delete: bool,
    overwrite_drift: bool,
    save: Callable[[Snapshot], None],
    now: Callable[[], str],
) -> ApplyResult:
    state = _State(snapshot, on_disk, names, save, now)
    outcomes: list[Outcome] = []
    skipped: list[Skipped] = []
    todo: list[PlanItem] = []
    for item in plan.items:
        reason = _skip_reason(item, allow_delete, overwrite_drift)
        if reason:
            skipped.append(Skipped(item, reason))
        else:
            todo.append(item)

    refreshed = _bookkeep(state, todo, outcomes)
    state.flush()

    creates = [i for i in todo if i.action in (Action.CREATE, Action.RECREATE)]
    updates = [
        i
        for i in todo
        if i.action is Action.UPDATE or (i.action is Action.ADOPT and i.needs_overwrite)
    ]
    deletes = [i for i in todo if i.action is Action.DELETE]
    for batch in _batches(creates):
        _create_batch(client, state, batch, outcomes)
    for batch in _batches(updates):
        _update_batch(client, state, batch, outcomes)
    for batch in _batches(deletes):
        _delete_batch(client, state, batch, outcomes)
    state.flush()
    return ApplyResult(state.snapshot, tuple(outcomes), tuple(skipped), refreshed)
