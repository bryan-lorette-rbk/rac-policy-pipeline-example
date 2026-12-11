"""Turn scope names into IDs and check category names. Matching is exact, ignoring case."""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from racpolicy.canon import CanonScope, CanonTarget
from racpolicy.errors import ConfigError
from racpolicy.models import DesiredPolicy, ScopeTarget


@dataclass(frozen=True)
class Resolved:
    scopes: dict[str, CanonScope]  # policy key -> scope as IDs
    agent_names: dict[str, str]  # id -> name
    tool_names: dict[str, str]


def _wanted(policies: Mapping[str, DesiredPolicy], dimension: str) -> dict[str, dict[str, Any]]:
    """casefolded name -> {"name": as written, "keys": [policy keys that use it]}."""
    wanted: dict[str, dict[str, Any]] = {}
    for key, policy in policies.items():
        target: ScopeTarget | None = getattr(policy.scope, dimension)
        for name in target.names if target else ():
            entry = wanted.setdefault(name.casefold(), {"name": name, "keys": []})
            entry["keys"].append(key)
    return wanted


def _match(
    kind: str,
    wanted: dict[str, dict[str, Any]],
    lookup: Callable[[Sequence[str]], list[dict[str, Any]]],
) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Returns (casefolded name -> id, id -> name, problems)."""
    if not wanted:
        return {}, {}, []
    found = lookup([entry["name"] for entry in wanted.values()])
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for node in found:
        by_name[node["name"].casefold()].append(node)
    ids: dict[str, str] = {}
    names: dict[str, str] = {}
    problems: list[str] = []
    for folded, entry in wanted.items():
        matches = by_name.get(folded, [])
        users = ", ".join(sorted(set(entry["keys"])))
        label = f"{kind} {entry['name']!r} (used by {users})"
        if not matches:
            problems.append(f"{label} matches no discovered {kind}")
        elif len(matches) > 1:
            listed = ", ".join(sorted(str(m["id"]) for m in matches))
            problems.append(f"{label} matches {len(matches)} {kind}s: {listed}")
        else:
            ids[folded] = str(matches[0]["id"])
            names[str(matches[0]["id"])] = matches[0]["name"]
    return ids, names, problems


def _target(target: ScopeTarget | None, ids: dict[str, str]) -> CanonTarget | None:
    if target is None:
        return None
    return CanonTarget(mode=target.mode, ids=tuple(ids[n.casefold()] for n in target.names))


def resolve(client: Any, policies: Mapping[str, DesiredPolicy]) -> Resolved:
    agent_ids, agent_names, problems = _match(
        "agent", _wanted(policies, "agents"), client.find_agents_by_name
    )
    tool_ids, tool_names, tool_problems = _match(
        "tool", _wanted(policies, "tools"), client.find_tools_by_name
    )
    problems += tool_problems

    used = {category for policy in policies.values() for category in policy.categories}
    if used:
        valid = set(client.list_categories())
        listed = ", ".join(sorted(valid))
        for category in sorted(used - valid):
            problems.append(f"category {category!r} does not exist; valid categories: {listed}")
    if problems:
        raise ConfigError(*problems)

    scopes = {
        key: CanonScope(
            agents=_target(policy.scope.agents, agent_ids),
            tools=_target(policy.scope.tools, tool_ids),
        )
        for key, policy in policies.items()
    }
    return Resolved(scopes=scopes, agent_names=agent_names, tool_names=tool_names)
