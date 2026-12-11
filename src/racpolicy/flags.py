"""Flags that make sure a person reads the changes that matter.

Flags are printed in the plan and never change an exit code. PROTECTION REDUCED marks a
change that lowers enforcement or coverage, which fails quietly. It says nothing about
whether the rule text is good. RULE CHANGED is any edit to rule text, which no enum
comparison can judge. ESCALATION can block or interrupt agents.
"""

from dataclasses import dataclass
from enum import StrEnum

from racpolicy.canon import CanonPolicy, CanonRule, CanonTarget
from racpolicy.models import Enforcement, ScopeMode, Severity, Status

ENFORCEMENT_RANK = {
    Enforcement.MONITOR: 0,
    Enforcement.ASK_FALLBACK_TO_MONITOR: 1,
    Enforcement.ASK_FALLBACK_TO_BLOCK: 2,
    Enforcement.BLOCK: 3,
}
_SEVERITY_RANK = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}
_KIND_ORDER = ["PROTECTION_REDUCED", "RULE_CHANGED", "ESCALATION"]


class FlagKind(StrEnum):
    PROTECTION_REDUCED = "PROTECTION_REDUCED"
    RULE_CHANGED = "RULE_CHANGED"
    ESCALATION = "ESCALATION"


@dataclass(frozen=True)
class Flag:
    kind: FlagKind
    field: str
    detail: str
    before: str | None = None
    after: str | None = None


def _sorted(flags: list[Flag]) -> list[Flag]:
    return sorted(flags, key=lambda f: (_KIND_ORDER.index(f.kind.value), f.field))


def _describe(target: CanonTarget | None) -> str:
    if target is None:
        return "all"
    return f"{target.mode.value} [{', '.join(target.ids)}]"


def _scope_flags(label: str, before: CanonTarget | None, after: CanonTarget | None) -> list[Flag]:
    """Classify a scope change for one dimension. Unclassifiable changes carry both flags.

    Comparing the sets of covered agents would mean listing every agent, so a switch
    between ONLY and ALL_EXCEPT, or a list that gains and loses IDs, is flagged both ways
    and a person decides.
    """
    if before == after:
        return []
    field = f"scope.{label}"
    moved = f"{_describe(before)} -> {_describe(after)}"

    def reduce(word: str = "narrowed") -> Flag:
        return Flag(FlagKind.PROTECTION_REDUCED, field, f"{label} scope {word}: {moved}")

    def widen(word: str = "widened") -> Flag:
        return Flag(FlagKind.ESCALATION, field, f"{label} scope {word}: {moved}")

    if before is None:
        return [reduce()]
    if after is None:
        return [widen()]
    if before.mode is not after.mode:
        return [reduce("changed"), widen("changed")]
    old, new = set(before.ids), set(after.ids)
    if new < old:
        return [widen()] if before.mode is ScopeMode.ALL_EXCEPT else [reduce()]
    if new > old:
        return [reduce()] if before.mode is ScopeMode.ALL_EXCEPT else [widen()]
    return [reduce("changed"), widen("changed")]


def _rule_text(rule: CanonRule | None) -> dict[str, str]:
    if rule is None:
        return {}
    text = {
        "rule.instructions": rule.instructions,
        "rule.definitions": rule.definitions or "",
        "rule.safe": rule.safe or "",
        "rule.violates": rule.violates or "",
    }
    text["rule.examples"] = "\n".join(
        f"[{example.classification.value}] {example.content}" for example in rule.examples
    )
    return text


def rule_flags(before: CanonRule | None, after: CanonRule | None) -> list[Flag]:
    """One flag per changed rule field, each with the full text before and after."""
    old, new = _rule_text(before), _rule_text(after)
    return [
        Flag(
            FlagKind.RULE_CHANGED,
            name,
            f"before:\n{old.get(name, '')}\nafter:\n{new[name]}",
            before=old.get(name, ""),
            after=new[name],
        )
        for name in new
        if old.get(name, "") != new[name]
    ]


def flags_for_change(before: CanonPolicy, after: CanonPolicy) -> list[Flag]:
    """Compare the live policy (before) to the file (after)."""
    flags: list[Flag] = []
    if before.status != after.status:
        if after.status is Status.INACTIVE:
            detail = "turned off: ACTIVE -> INACTIVE"
            flags.append(Flag(FlagKind.PROTECTION_REDUCED, "status", detail))
        else:
            flags.append(Flag(FlagKind.ESCALATION, "status", "turned on: INACTIVE -> ACTIVE"))
    if before.enforcement != after.enforcement:
        moved = f"{before.enforcement.value} -> {after.enforcement.value}"
        if ENFORCEMENT_RANK[after.enforcement] < ENFORCEMENT_RANK[before.enforcement]:
            detail = f"enforcement lowered: {moved}"
            flags.append(Flag(FlagKind.PROTECTION_REDUCED, "enforcement", detail))
        else:
            flags.append(Flag(FlagKind.ESCALATION, "enforcement", f"enforcement raised: {moved}"))
    for field in ("monitored_surfaces", "enforced_surfaces"):
        removed = set(getattr(before, field)) - set(getattr(after, field))
        if removed:
            names = ", ".join(sorted(s.value for s in removed))
            flags.append(Flag(FlagKind.PROTECTION_REDUCED, field, f"surface removed: {names}"))
    if _SEVERITY_RANK[after.severity] < _SEVERITY_RANK[before.severity]:
        moved = f"{before.severity.value} -> {after.severity.value}"
        flags.append(Flag(FlagKind.PROTECTION_REDUCED, "severity", f"severity lowered: {moved}"))
    removed_categories = sorted(set(before.categories) - set(after.categories))
    if removed_categories:
        detail = f"category removed: {', '.join(removed_categories)}"
        flags.append(Flag(FlagKind.PROTECTION_REDUCED, "categories", detail))
    flags += _scope_flags("agents", before.scope.agents, after.scope.agents)
    flags += _scope_flags("tools", before.scope.tools, after.scope.tools)
    flags += rule_flags(before.rule, after.rule)
    return _sorted(flags)


def flags_for_create(policy: CanonPolicy) -> list[Flag]:
    """A new policy has nothing to compare. Show its rule, and flag it if it can interrupt."""
    flags = rule_flags(None, policy.rule)
    if policy.status is Status.ACTIVE and policy.enforcement is not Enforcement.MONITOR:
        detail = f"created ACTIVE with {policy.enforcement.value}"
        flags.append(Flag(FlagKind.ESCALATION, "enforcement", detail))
    return _sorted(flags)


def flags_for_recreate(baseline: CanonPolicy, policy: CanonPolicy) -> list[Flag]:
    """A recreate has no live policy, so the baseline is compared to the file.

    The tenant has nothing right now, so the create-time ESCALATION for a new ACTIVE
    blocking or asking policy is kept too, unless the comparison already flags that field.
    """
    flags = flags_for_change(baseline, policy)
    seen = {(f.kind, f.field) for f in flags}
    flags += [
        f
        for f in flags_for_create(policy)
        if f.kind is FlagKind.ESCALATION and (f.kind, f.field) not in seen
    ]
    return _sorted(flags)


def delete_flag() -> Flag:
    detail = (
        "delete archives the policy and dismisses its open alerts; "
        "the API reference documents no restore"
    )
    return Flag(FlagKind.PROTECTION_REDUCED, "delete", detail)
