"""Turn a plan into text a reviewer can read. Reduced protection comes first."""

from collections import Counter
from collections.abc import Mapping

from racpolicy.canon import CanonPolicy, CanonScope, CanonTarget
from racpolicy.flags import FlagKind, rule_flags
from racpolicy.plan import Action, Origin, Plan, PlanItem

_NOUN = {
    Action.CREATE: "to create",
    Action.RECREATE: "to recreate",
    Action.ADOPT: "to adopt",
    Action.REKEY: "to re-key",
    Action.UPDATE: "to update",
    Action.DELETE: "to delete",
    Action.REFRESH: "baselines to refresh",
}
_FLAG_TITLES = {
    FlagKind.PROTECTION_REDUCED: (
        "PROTECTION REDUCED: applying this would lower enforcement or coverage in the tenant"
    ),
    FlagKind.RULE_CHANGED: "RULE CHANGED: read the rule text (- removed, + added)",
    FlagKind.ESCALATION: "ESCALATION: applying this could block or interrupt agents",
}
_RULE_FIELDS = ("definitions", "safe", "violates")


def summary_line(plan: Plan) -> str:
    counts = Counter(item.action for item in plan.items)
    parts = [f"{counts[action]} {_NOUN[action]}" for action in Action if counts[action]]
    if plan.unmanaged:
        parts.append(f"{len(plan.unmanaged)} unmanaged")
    return ", ".join(parts) or "no changes"


def _scope_text(
    target: CanonTarget | None,
    names: Mapping[str, str],
) -> str:
    if target is None:
        return "all"
    labelled = [f"{names[i]} ({i})" if i in names else i for i in target.ids]
    return f"{target.mode.value} [{', '.join(labelled)}]"


def _scope_lines(
    before: CanonScope | None,
    after: CanonScope | None,
    agent_names: Mapping[str, str],
    tool_names: Mapping[str, str],
) -> list[str]:
    lines = []
    for label, names in (("agents", agent_names), ("tools", tool_names)):
        old = getattr(before, label) if before else None
        new = getattr(after, label) if after else None
        if before is not None and old == new:
            continue
        if before is None:
            lines.append(f"scope.{label}: {_scope_text(new, names)}")
        else:
            lines.append(f"scope.{label}: {_scope_text(old, names)} -> {_scope_text(new, names)}")
    return lines


def diff_lines(
    before: CanonPolicy | None,
    after: CanonPolicy | None,
    agent_names: Mapping[str, str] | None = None,
    tool_names: Mapping[str, str] | None = None,
) -> list[str]:
    """The settings that differ. Rule text is shown by its flag, never summarised here."""
    if after is None:
        return []
    agents, tools = agent_names or {}, tool_names or {}
    fields = ("status", "enforcement", "severity", "name", "description")
    lines = []
    for field in fields:
        new = getattr(after, field)
        if before is None:
            if field in ("status", "enforcement", "severity"):
                lines.append(f"{field}: {getattr(new, 'value', new)}")
            continue
        old = getattr(before, field)
        if old != new:
            lines.append(f"{field}: {getattr(old, 'value', old)} -> {getattr(new, 'value', new)}")
    for field in ("monitored_surfaces", "enforced_surfaces", "categories"):
        new = tuple(getattr(v, "value", v) for v in getattr(after, field))
        old = tuple(getattr(v, "value", v) for v in getattr(before, field)) if before else None
        if old is None or old != new:
            before_text = f"[{', '.join(old)}] -> " if old is not None else ""
            lines.append(f"{field}: {before_text}[{', '.join(new)}]")
    lines += _scope_lines(before.scope if before else None, after.scope, agents, tools)
    return lines


def _flag_lines(items: list[PlanItem]) -> list[str]:
    """One line per flag, reduced protection first. Rule text is shown in full below it."""
    lines: list[str] = []
    for kind in FlagKind:
        flagged = [(item.key, flag) for item in items for flag in item.flags if flag.kind is kind]
        if not flagged:
            continue
        lines.append(_FLAG_TITLES[kind])
        for key, flag in flagged:
            if kind is FlagKind.RULE_CHANGED:
                lines.append(f"  {key} {flag.field}")
                lines += _rule_block(flag.before or "", flag.after or "")
            else:
                lines.append(f"  {kind.value.replace('_', ' ')} {key} {flag.field}: {flag.detail}")
        lines.append("")
    return lines


def _rule_block(before: str, after: str) -> list[str]:
    """Show a rule change as removed and added text, never cut off."""
    lines = [f"      - {line}" for line in before.split("\n")] if before else []
    lines += [f"      + {line}" for line in after.split("\n")] if after else []
    return lines


def _tenant_changes(item: PlanItem) -> list[str]:
    if item.live is None or item.baseline is None or item.live == item.baseline:
        return []
    body = [f"    {line}" for line in diff_lines(item.baseline, item.live)]
    for flag in rule_flags(item.baseline.rule, item.live.rule):
        body.append(f"    {flag.field}")
        body += [f"    {line}" for line in _rule_block(flag.before or "", flag.after or "")]
    if not body:
        return []
    return ["changed in the tenant since last applied:"] + body


def _item_lines(item: PlanItem, agents: Mapping[str, str], tools: Mapping[str, str]) -> list[str]:
    title = f"{item.action.value} {item.key}"
    if item.action is Action.REKEY:
        title += f"  (was {item.old_key})"
    if item.origin is not None:
        title += f"  [{item.origin.value}]"
    lines = [title]
    if item.action is Action.DELETE:
        lines.append("  archives the policy and dismisses its open alerts;")
        lines.append("  the API reference documents no restore")
        lines.append("  needs --allow-delete")
        lines += [f"  {line}" for line in _tenant_changes(item)]
        return lines
    if item.action in (Action.UPDATE, Action.ADOPT):
        lines += [f"  {line}" for line in diff_lines(item.live, item.want, agents, tools)]
    elif item.action in (Action.CREATE, Action.RECREATE):
        lines += [f"  {line}" for line in diff_lines(None, item.want, agents, tools)]
    if item.origin in (Origin.TENANT_DRIFT, Origin.BOTH_CHANGED):
        lines += [f"  {line}" for line in _tenant_changes(item)]
    if item.action is Action.RECREATE:
        lines.append("  the policy was removed from the tenant;")
        lines.append("  applying creates it again with a new ID")
    if item.needs_overwrite:
        lines.append("  needs --overwrite-drift")
    return lines


def render_plan(
    plan: Plan,
    agent_names: Mapping[str, str] | None = None,
    tool_names: Mapping[str, str] | None = None,
) -> str:
    agents, tools = agent_names or {}, tool_names or {}
    if not plan.items and not plan.unmanaged:
        return "No changes.\n"
    out = [f"Plan: {summary_line(plan)}", ""]
    out += _flag_lines(list(plan.items))
    pending = plan.pending()
    if pending:
        for item in pending:
            out += _item_lines(item, agents, tools)
            out.append("")
    elif plan.items:
        out += ["No changes to apply. The snapshot baselines will be refreshed.", ""]
    else:
        out += ["No changes.", ""]
    if plan.unmanaged:
        out.append("Unmanaged policies (never modified or deleted by this repo):")
        out += [f"  {u.name}  [{u.source.value}]  {u.id}" for u in plan.unmanaged]
        out.append("")
    return "\n".join(out)
